"""A fake chat model and canned good data for tests. Nothing here touches the network."""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk


def good_outputs(slug: str) -> dict[str, Any]:
    """Valid answers for every step of the content graph, built from the seed."""
    from app.seed.load_seed import load_seed_bundle

    entry = next(topic for topic in load_seed_bundle() if topic.slug == slug)
    steps = entry.lesson["steps"] if entry.lesson else []
    questions = copy.deepcopy(entry.questions)
    return {
        "Notes": {**copy.deepcopy(entry.notes), "title": entry.notes["title"] + " (AI)"},
        "NarrationOutput": {"narrations": [f"AI: {step['fact']}" for step in steps]},
        "QuestionSet": {"questions": questions},
        "AnswerCheckOutput": {
            "answers": [
                {"index": index, "chosen_index": question["correct_index"]}
                for index, question in enumerate(questions)
            ]
        },
        "ReviewOutput": {"notes_ok": True, "narration_ok": True, "issues": []},
    }


def make_question(stem: str = "Which statement is true?", correct: int = 0) -> dict[str, Any]:
    """A valid question. Stems must be at least 5 characters long."""
    options = [
        {"text": f"Option {index}", "misunderstanding": None if index == correct else f"Mistake {index}"}
        for index in range(4)
    ]
    return {
        "stem": stem,
        "options": options,
        "correct_index": correct,
        "explanation": "Option text explains why this is the right one.",
        "difficulty": "easy",
    }


def remedial_outputs() -> dict[str, Any]:
    """Valid answers for the remedial graph."""
    return {
        "RemedialNotes": {
            "title": "Clearing up the mix-up",
            "sections": [
                {
                    "purpose": "misconception",
                    "heading": "Why that idea is off",
                    "body": "The list does not have to be sorted for linear search, so that worry does not apply here.",
                    "example": None,
                },
                {
                    "purpose": "counter_example",
                    "heading": "A list that breaks the wrong idea",
                    "body": "Take 7, 2, 9, 1. The middle value is 9, yet 2 is smaller and sits on the right.",
                    "example": "7, 2, 9, 1",
                },
                {
                    "purpose": "correct_idea",
                    "heading": "The right idea",
                    "body": "Check each item from the start until you find the target or run out of items.",
                    "example": None,
                },
            ],
            "check_questions": [make_question("What does linear search do first?", 1), make_question("When does it stop?", 2)],
        },
        "RemedialReviewOutput": {"ok": True, "issues": []},
    }


def syllabus_output() -> dict[str, Any]:
    """A TopicList as the AI would return it for a small DSA syllabus."""
    return {
        "units": [
            {
                "title": "Searching",
                "topics": [
                    {"title": "Binary Search", "prerequisites": []},
                    {"title": "Linear Search", "prerequisites": []},
                ],
            },
            {"title": "Sorting", "topics": [{"title": "Bubble Sort", "prerequisites": []}]},
            {
                "title": "Trees",
                "topics": [
                    {"title": "Binary search tree insertion and in-order traversal", "prerequisites": []}
                ],
            },
            {"title": "Arrays", "topics": [{"title": "Two pointers", "prerequisites": ["Linear Search"]}]},
        ]
    }


def default_chat_reply(messages: list[Any]) -> str:
    """A Dost reply that talks about the current step found in the system prompt."""
    system = str(messages[0].content)
    fact = ""
    for line in system.splitlines():
        if line.strip().startswith("fact:"):
            fact = line.split("fact:", 1)[1].strip()
            break
    if fact:
        return f"Chalo, is step pe dhyan dete hain: {fact} Yeh samajh aaya?"
    return "Chalo, batao kya doubt hai? Main simple words mein samjhaunga."


class _Structured:
    """The runnable returned by with_structured_output."""

    def __init__(self, llm: "FakeLLM", schema: type, include_raw: bool) -> None:
        self.llm = llm
        self.schema = schema
        self.include_raw = include_raw

    async def ainvoke(self, messages: list[Any], **_kwargs: Any) -> Any:
        self.llm.calls.append({"schema": self.schema.__name__, "messages": list(messages)})
        self.llm.active += 1
        self.llm.max_active = max(self.llm.max_active, self.llm.active)
        try:
            if self.llm.delay:
                await asyncio.sleep(self.llm.delay)
        finally:
            self.llm.active -= 1
        name = self.schema.__name__
        queue = self.llm.script.get(name)
        if queue:
            output = queue.pop(0) if len(queue) > 1 else queue[0]
        elif name in self.llm.defaults:
            output = self.llm.defaults[name]
        elif name == "AnswerCheckOutput" and self.llm.last_questions is not None:
            output = []
        else:
            raise AssertionError(f"FakeLLM has no answer for {name}")
        if name == "AnswerCheckOutput" and isinstance(output, list):
            # A list of ints means "the blind answer key disagrees on these
            # question indexes and agrees on the rest".
            output = {
                "answers": [
                    {
                        "index": index,
                        "chosen_index": (question["correct_index"] + (1 if index in output else 0)) % 4,
                    }
                    for index, question in enumerate(self.llm.last_questions or [])
                ]
            }
        if isinstance(output, BaseException):
            raise output
        if name == "QuestionSet" and isinstance(output, dict) and "questions" in output:
            self.llm.last_questions = output["questions"]
        if self.include_raw:
            raw = AIMessage(
                content=json.dumps(output, default=str),
                usage_metadata={"input_tokens": 12, "output_tokens": 8, "total_tokens": 20},
            )
            return {"raw": raw, "parsed": output, "parsing_error": None}
        return output


class FakeLLM:
    """Stands in for a LangChain chat model. Never touches the network."""

    def __init__(self, model: str = "fake-model") -> None:
        self.model = model
        self.script: dict[str, list[Any]] = {}
        self.defaults: dict[str, Any] = dict(remedial_outputs())
        self.calls: list[dict[str, Any]] = []
        self.delay: float = 0.0
        self.chat_reply: str | None = None
        self.last_questions: list[dict[str, Any]] | None = None
        self.start_errors: list[BaseException] = []  # raised when a chat stream starts
        self.active = 0  # structured calls running right now
        self.max_active = 0  # the most that ever ran at once

    def answer(self, schema_name: str, *outputs: Any) -> None:
        """Queue answers for a schema. The last one is repeated."""
        self.script[schema_name] = list(outputs)

    def use_good_data(self, slug: str) -> None:
        self.defaults.update(good_outputs(slug))

    def calls_for(self, schema_name: str) -> int:
        return sum(1 for call in self.calls if call["schema"] == schema_name)

    def with_structured_output(self, schema: type, include_raw: bool = False, **_kwargs: Any) -> _Structured:
        return _Structured(self, schema, include_raw)

    async def astream(self, messages: list[Any], **_kwargs: Any):
        self.calls.append({"schema": "chat", "messages": list(messages)})
        if self.start_errors:
            raise self.start_errors.pop(0)
        if self.delay:
            await asyncio.sleep(self.delay)
        text = self.chat_reply if self.chat_reply is not None else default_chat_reply(messages)
        pieces = [text[index : index + 12] for index in range(0, len(text), 12)] or [""]
        for index, piece in enumerate(pieces):
            chunk = AIMessageChunk(content=piece)
            if index == len(pieces) - 1:
                chunk.usage_metadata = {"input_tokens": 20, "output_tokens": 9, "total_tokens": 29}
            yield chunk


def parse_sse(text: str) -> list[dict[str, Any]]:
    """Parse a server-sent event stream body into [{event, data}]."""
    events: list[dict[str, Any]] = []
    for block in text.split("\n\n"):
        name = None
        payload: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload.append(line.split(":", 1)[1].strip())
        if name is not None:
            events.append({"event": name, "data": json.loads("\n".join(payload)) if payload else {}})
    return events


def wait_for_job(client: Any, job_id: int, timeout: float = 15.0) -> dict[str, Any]:
    """Poll GET /api/jobs/{id} until the job is done or failed."""
    import time

    deadline = time.monotonic() + timeout
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "failed") or time.monotonic() > deadline:
            return job
        time.sleep(0.05)
