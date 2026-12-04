"""Content graph: one topic -> notes, a narrated lesson and a quiz, checked and saved.

    load_tracer (plain code, runs the tracer)
      -> in parallel: write_notes, write_narration, write_questions
      -> validate_schema (plain code)
      -> check_answers (a second AI call answers the quiz without the key)
      -> check_narration (plain code)
      -> review (AI)
      -> route

route:  all passed                      -> save as approved
        failed and retries < MAX_RETRIES -> redo only the failed part
        failed and retries >= MAX_RETRIES -> seed fallback, status 'fallback'
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.config import get_settings
from app.errors import AIError
from app.llm import prompts
from app.llm.factory import configured_model
from app.llm.reasons import describe, first_error
from app.llm.retry import call_structured
from app.schemas.lesson import (
    NarrationOutput,
    TraceLesson,
    numbers_not_in_step,
    validate_narration,
)
from app.schemas.notes import Notes
from app.schemas.quiz import AnswerCheckOutput, QuestionSet, ReviewOutput
from app.services import content as content_service

logger = logging.getLogger("app.content")

MIN_QUESTIONS = 4
PARTS = ("notes", "narration", "questions")


def merge_list(left: list[str] | None, right: list[str] | None) -> list[str]:
    """Append lists from parallel nodes. None means 'reset to empty'."""
    if right is None:
        return []
    return [*(left or []), *right]


def merge_dict(left: dict[str, str] | None, right: dict[str, str] | None) -> dict[str, str]:
    return {**(left or {}), **(right or {})}


class ContentState(TypedDict, total=False):
    topic: dict[str, Any]
    tracer_key: str | None
    lesson: dict[str, Any] | None  # tracer steps, narration None until written
    notes: dict[str, Any] | None
    narration: list[str] | None
    questions: list[dict[str, Any]] | None
    checks: dict[str, Any]
    failed: Annotated[list[str], merge_list]
    ai_failed: Annotated[list[str], merge_list]
    errors: Annotated[list[str], merge_list]
    ai_errors: Annotated[list[dict[str, Any]], merge_list]
    warnings: Annotated[list[str], merge_list]
    models: Annotated[dict[str, str], merge_dict]
    retries: int
    status: str
    message: str
    reason: str
    redo: list[str]
    question_regen_used: bool
    regen_requested: bool
    questions_checked: bool
    notes_reviewed: bool
    narration_reviewed: bool
    narration_warning_retried: bool
    narration_warnings_seen: int
    final_failure: bool
    outcome: str


def initial_state(topic: dict[str, Any]) -> ContentState:
    return {
        "topic": topic,
        "tracer_key": topic.get("tracer_key"),
        "lesson": None,
        "notes": None,
        "narration": None,
        "questions": None,
        "checks": {},
        "failed": [],
        "ai_failed": [],
        "errors": [],
        "ai_errors": [],
        "warnings": [],
        "models": {},
        "retries": 0,
        "status": "running",
        "message": "",
        "reason": "",
        "redo": [],
        "question_regen_used": False,
        "regen_requested": False,
        "questions_checked": False,
        "notes_reviewed": False,
        "narration_reviewed": False,
        "narration_warning_retried": False,
        "narration_warnings_seen": 0,
        "final_failure": False,
    }


def _ai_failure(part: str, exc: Exception) -> dict[str, Any]:
    return {
        "failed": [part],
        "ai_failed": [part],
        "errors": [f"{part}: {exc}"],
        "ai_errors": [{"part": part, **describe(exc)}],
    }


def _model_used(used: dict[str, str], role: str) -> str:
    """The model that answered, or the configured one when it is not known."""
    return used.get("model") or configured_model(role)


def _fallback_reason(state: ContentState) -> str:
    """A short code for why the topic is falling back."""
    error = first_error(state.get("ai_errors") or [], PARTS + ("review",))
    if error is not None:
        return str(error["reason"])
    failed = set(state.get("failed") or [])
    if int(state.get("narration_warnings_seen") or 0) >= 2:
        return "narration_mismatch"
    if "questions" in failed and state.get("question_regen_used"):
        return "answers_disagreed"
    if failed & {"notes", "narration"}:
        return "review_rejected"
    return "invalid_output" if failed else "checks_failed"


# --- nodes -------------------------------------------------------------------


def load_tracer(state: ContentState) -> dict[str, Any]:
    """Plain code: run the real algorithm and record its steps."""
    tracer_key = state.get("tracer_key")
    if not tracer_key:
        return {"lesson": None}
    return {"lesson": content_service.build_lesson(tracer_key)}


async def write_notes(state: ContentState) -> dict[str, Any]:
    used: dict[str, str] = {}
    try:
        notes = await call_structured(
            "notes",
            prompts.SYSTEM_NOTES,
            prompts.notes_user_message(state["topic"], state.get("lesson")),
            Notes,
            used=used,
        )
    except AIError as exc:
        return {**_ai_failure("notes", exc), "notes": None, "notes_reviewed": False}
    return {
        "notes": notes.model_dump(),
        "notes_reviewed": False,
        "models": {"notes": _model_used(used, "notes")},
    }


async def write_narration(state: ContentState) -> dict[str, Any]:
    """The AI writes one sentence per tracer step. The steps themselves are ours."""
    lesson = state.get("lesson")
    if not lesson:
        return {"narration": None}

    def check(output: NarrationOutput) -> None:
        validate_narration(output.narrations, len(lesson["steps"]))

    used: dict[str, str] = {}
    try:
        output = await call_structured(
            "notes",
            prompts.SYSTEM_NARRATION,
            prompts.narration_user_message(lesson),
            NarrationOutput,
            validate=check,
            used=used,
        )
    except AIError as exc:
        return {**_ai_failure("narration", exc), "narration": None, "narration_reviewed": False}
    return {
        "narration": output.narrations,
        "narration_reviewed": False,
        "models": {"notes": _model_used(used, "notes")},
    }


async def write_questions(state: ContentState) -> dict[str, Any]:
    used: dict[str, str] = {}
    try:
        question_set = await call_structured(
            "quiz",
            prompts.SYSTEM_QUESTIONS,
            prompts.questions_user_message(state["topic"], state.get("lesson")),
            QuestionSet,
            used=used,
        )
    except AIError as exc:
        return {**_ai_failure("questions", exc), "questions": None, "regen_requested": False}
    return {
        "questions": [question.model_dump() for question in question_set.questions],
        "questions_checked": False,
        "regen_requested": False,
        "models": {"quiz": _model_used(used, "quiz")},
    }


def validate_schema(state: ContentState) -> dict[str, Any]:
    """Plain code: validate every AI answer again, and check the narration lines up."""
    checks = dict(state.get("checks") or {})
    failed: list[str] = []

    notes = state.get("notes")
    if notes is None:
        failed.append("notes")
        checks["notes"] = "missing"
    else:
        try:
            Notes.model_validate(notes)
            checks["notes"] = "ok"
        except ValidationError as exc:
            failed.append("notes")
            checks["notes"] = f"invalid ({exc.error_count()} problems)"

    lesson = state.get("lesson")
    narration = state.get("narration")
    if lesson is not None:
        if narration is None:
            failed.append("narration")
            checks["narration"] = "missing"
        else:
            try:
                validate_narration(narration, len(lesson["steps"]))
                TraceLesson.model_validate(content_service.with_narration(lesson, narration))
                checks["narration"] = "ok"
            except (ValueError, ValidationError) as exc:
                failed.append("narration")
                checks["narration"] = f"invalid: {exc}"

    questions = state.get("questions")
    if not questions:
        failed.append("questions")
        checks["questions"] = "missing"
    else:
        try:
            QuestionSet.model_validate({"questions": questions})
            checks["questions"] = "ok"
        except ValidationError as exc:
            failed.append("questions")
            checks["questions"] = f"invalid ({exc.error_count()} problems)"

    return {"checks": checks, "failed": failed}


async def check_answers(state: ContentState) -> dict[str, Any]:
    """A second AI call answers the quiz without seeing the key.

    A question whose two answers disagree is removed. If fewer than 4 survive,
    new questions are requested once; if that still fails, the graph falls back.
    """
    questions = state.get("questions")
    if not questions or state.get("questions_checked"):
        return {}
    checks = dict(state.get("checks") or {})

    def check(output: AnswerCheckOutput) -> None:
        indexes = sorted(item.index for item in output.answers)
        if indexes != list(range(len(questions))):
            raise ValueError(
                f"every question needs exactly one answer: expected indexes 0 to "
                f"{len(questions) - 1}, got {indexes}"
            )

    try:
        result = await call_structured(
            "quiz",
            prompts.SYSTEM_ANSWER_CHECK,
            prompts.answer_check_user_message(questions),
            AnswerCheckOutput,
            validate=check,
        )
    except AIError as exc:
        return {**_ai_failure("questions", exc), "checks": {**checks, "answers": "error"}}

    chosen = {item.index: item.chosen_index for item in result.answers}
    kept = [
        question
        for index, question in enumerate(questions)
        if chosen.get(index) == question["correct_index"]
    ]
    removed = [index for index in range(len(questions)) if chosen.get(index) != questions[index]["correct_index"]]
    checks["answers"] = {"kept": len(kept), "removed": removed}
    update: dict[str, Any] = {
        "checks": checks,
        "questions": kept,
        "questions_checked": True,
    }
    if len(kept) < MIN_QUESTIONS:
        note = f"only {len(kept)} of {len(questions)} questions passed the answer check"
        if not state.get("question_regen_used"):
            update.update(
                {
                    "question_regen_used": True,
                    "regen_requested": True,
                    "questions_checked": False,
                    "warnings": [note + "; asking for new questions once"],
                }
            )
        else:
            update.update(
                {
                    "failed": ["questions"],
                    "final_failure": True,
                    "errors": [note + " after one retry"],
                }
            )
    return update


def check_narration(state: ContentState) -> dict[str, Any]:
    """Plain code: right length, nothing empty, and every number in a narration
    shows in that step's vars, view or fact. Mismatches are warnings that
    trigger one retry of the narration."""
    lesson = state.get("lesson")
    narration = state.get("narration")
    if not lesson or narration is None:
        return {}
    checks = dict(state.get("checks") or {})
    warnings: list[str] = []
    if len(narration) != len(lesson["steps"]):
        warnings.append(
            f"narration has {len(narration)} entries for {len(lesson['steps'])} steps"
        )
    for number, (text, step) in enumerate(zip(narration, lesson["steps"]), start=1):
        if not text.strip():
            warnings.append(f"step {number}: the narration is empty")
            continue
        extra = numbers_not_in_step(text, step)
        if extra:
            warnings.append(
                f"step {number}: the narration mentions {', '.join(sorted(extra))}, "
                "which the step does not show"
            )
    checks["narration_warnings"] = warnings
    update: dict[str, Any] = {"checks": checks, "warnings": warnings}
    if warnings:
        seen = int(state.get("narration_warnings_seen") or 0) + 1
        update["narration_warnings_seen"] = seen
        update["narration_warning_retried"] = True
        update["failed"] = ["narration"]
        if seen >= 2:
            # The one retry is spent. The seed narration always matches the
            # steps, so from here the graph falls back instead of looping.
            update["final_failure"] = True
            update["errors"] = [
                "narration still mentions numbers the steps do not show after one retry"
            ]
    return update


async def review(state: ContentState) -> dict[str, Any]:
    """AI review: are the notes correct, and does the narration match each fact?"""
    notes = state.get("notes")
    lesson = state.get("lesson")
    narration = state.get("narration")
    need_notes = notes is not None and not state.get("notes_reviewed")
    need_narration = lesson is not None and narration is not None and not state.get("narration_reviewed")
    if not need_notes and not need_narration:
        return {}
    checks = dict(state.get("checks") or {})
    used: dict[str, str] = {}
    try:
        result = await call_structured(
            "review",
            prompts.SYSTEM_REVIEW,
            prompts.review_user_message(state["topic"], notes, lesson, narration),
            ReviewOutput,
            used=used,
        )
    except AIError as exc:
        failed = (["notes"] if need_notes else []) + (["narration"] if need_narration else [])
        return {
            "failed": failed,
            "ai_failed": failed,
            "errors": [f"review: {exc}"],
            "ai_errors": [{"part": "review", **describe(exc)}],
            "checks": {**checks, "review": "error"},
        }

    failed = []
    checks["review"] = {
        "notes_ok": result.notes_ok,
        "narration_ok": result.narration_ok,
        "issues": result.issues,
    }
    update: dict[str, Any] = {"checks": checks, "models": {"review": _model_used(used, "review")}}
    if need_notes:
        update["notes_reviewed"] = True
        if not result.notes_ok:
            failed.append("notes")
    if need_narration:
        update["narration_reviewed"] = True
        if not result.narration_ok:
            failed.append("narration")
    if failed:
        update["failed"] = failed
        update["errors"] = ["review: " + issue for issue in result.issues] or [
            "review: the reviewer rejected " + ", ".join(failed)
        ]
    return update


def route(state: ContentState) -> dict[str, Any]:
    """Decide: approved, redo the failed parts, or fall back."""
    failed = sorted(set(state.get("failed") or []))
    if not failed:
        return {"status": "approved", "message": "All checks passed.", "failed": None, "redo": []}

    applicable = {"notes", "questions"}
    if state.get("lesson"):
        applicable.add("narration")
    # When every AI step failed (no key, quota, provider down) a retry cannot help.
    total_failure = applicable <= set(state.get("ai_failed") or [])
    final = bool(state.get("final_failure")) or (
        bool(state.get("question_regen_used")) and "questions" in failed
    )
    if total_failure or final or state.get("retries", 0) >= get_settings().max_retries:
        return {
            "status": "fallback",
            "reason": _fallback_reason(state),
            "message": "Some checks failed, so the seed fallback was used.",
            "failed": None,
            "redo": [],
        }
    return {
        "status": "retrying",
        "message": "Retrying: " + ", ".join(failed),
        "retries": state.get("retries", 0) + 1,
        "failed": None,
        "ai_failed": None,
        # The errors of this pass only: a part that is redone may now pass.
        "ai_errors": None,
        "redo": [f"write_{part}" for part in failed if part in applicable],
    }


def save_approved(state: ContentState) -> dict[str, Any]:
    lesson = state.get("lesson")
    narration = state.get("narration")
    merged = (
        content_service.with_narration(lesson, narration)
        if lesson and narration is not None
        else None
    )
    content_service.persist_generated(
        state["topic"],
        state.get("notes"),
        merged,
        state.get("questions"),
        status="approved",
        models=state.get("models") or {},
    )
    return {"status": "approved", "outcome": "approved", "message": "All checks passed and the content was saved."}


def save_fallback(state: ContentState) -> dict[str, Any]:
    slug = state["topic"]["slug"]
    error = first_error(state.get("ai_errors") or [], PARTS + ("review",))
    if error is not None:
        logger.warning("content fallback for %s: %s: %s", slug, error["class"], error["message"])
    else:
        logger.warning("content fallback for %s: the checks failed (%s)", slug, state.get("reason"))
    outcome = content_service.persist_fallback(slug)
    message = (
        "Some checks failed, so the seed fallback was saved."
        if outcome == "fallback"
        else "Some checks failed, so the approved content already saved was kept."
    )
    return {
        "status": "fallback",
        "outcome": outcome,
        "reason": state.get("reason") or "",
        "message": message,
    }


# --- edges -------------------------------------------------------------------


def _after_tracer(state: ContentState) -> list[str]:
    nodes = ["write_notes", "write_questions"]
    if state.get("lesson"):
        nodes.append("write_narration")
    return nodes


def _after_answers(state: ContentState) -> str:
    return "write_questions" if state.get("regen_requested") else "check_narration"


def _after_route(state: ContentState) -> Any:
    if state.get("status") == "approved":
        return "save_approved"
    if state.get("status") == "fallback":
        return "save_fallback"
    return list(state.get("redo") or []) or "save_fallback"


def build_content_graph() -> Any:
    graph = StateGraph(ContentState)
    graph.add_node("load_tracer", load_tracer)
    graph.add_node("write_notes", write_notes)
    graph.add_node("write_narration", write_narration)
    graph.add_node("write_questions", write_questions)
    graph.add_node("validate_schema", validate_schema)
    graph.add_node("check_answers", check_answers)
    graph.add_node("check_narration", check_narration)
    graph.add_node("review", review)
    graph.add_node("route", route)
    graph.add_node("save_approved", save_approved)
    graph.add_node("save_fallback", save_fallback)

    graph.add_edge(START, "load_tracer")
    graph.add_conditional_edges(
        "load_tracer", _after_tracer, ["write_notes", "write_narration", "write_questions"]
    )
    for writer in ("write_notes", "write_narration", "write_questions"):
        graph.add_edge(writer, "validate_schema")
    graph.add_edge("validate_schema", "check_answers")
    graph.add_conditional_edges(
        "check_answers", _after_answers, {"write_questions": "write_questions", "check_narration": "check_narration"}
    )
    graph.add_edge("check_narration", "review")
    graph.add_edge("review", "route")
    graph.add_conditional_edges(
        "route",
        _after_route,
        ["write_notes", "write_narration", "write_questions", "save_approved", "save_fallback"],
    )
    graph.add_edge("save_approved", END)
    graph.add_edge("save_fallback", END)
    return graph.compile()


content_graph = build_content_graph()
