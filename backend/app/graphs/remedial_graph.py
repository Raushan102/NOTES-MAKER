"""Remedial graph: focused notes for a weak topic.

Input: the topic and up to 3 wrong answers with the misunderstanding behind
each. The notes explain why the misunderstanding is wrong, give a
counter-example, state the correct idea, and end with 2 check questions.

    write_remedial -> validate_remedial -> review_remedial -> route_remedial
    route: passed -> save as approved
           failed and retries left -> write again
           failed and no retries left -> save as fallback
           the AI never answered -> fail the job with a clear message
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from app.config import get_settings
from app.errors import AIError, AIProviderError
from app.graphs.content_graph import merge_dict, merge_list
from app.llm import prompts
from app.llm.factory import configured_model
from app.llm.reasons import describe, first_error
from app.llm.retry import call_structured
from app.schemas.notes import RemedialNotes, RemedialReviewOutput
from app.services import content as content_service

logger = logging.getLogger("app.content")

MAX_WRONG_ANSWERS = 3


class RemedialState(TypedDict, total=False):
    topic: dict[str, Any]
    wrong_answers: list[dict[str, Any]]
    notes: dict[str, Any] | None
    checks: dict[str, Any]
    failed: Annotated[list[str], merge_list]
    ai_failed: Annotated[list[str], merge_list]
    errors: Annotated[list[str], merge_list]
    ai_errors: Annotated[list[dict[str, Any]], merge_list]
    models: Annotated[dict[str, str], merge_dict]
    retries: int
    status: str
    message: str
    reason: str


def initial_state(topic: dict[str, Any], wrong_answers: list[dict[str, Any]]) -> RemedialState:
    return {
        "topic": topic,
        "wrong_answers": list(wrong_answers)[:MAX_WRONG_ANSWERS],
        "notes": None,
        "checks": {},
        "failed": [],
        "ai_failed": [],
        "errors": [],
        "ai_errors": [],
        "models": {},
        "retries": 0,
        "status": "running",
        "message": "",
        "reason": "",
    }


def _ai_failure(part: str, exc: Exception) -> dict[str, Any]:
    return {
        "failed": ["notes"],
        "ai_failed": ["notes"],
        "errors": [f"{part}: {exc}"],
        "ai_errors": [{"part": part, **describe(exc)}],
    }


async def write_remedial(state: RemedialState) -> dict[str, Any]:
    used: dict[str, str] = {}
    try:
        notes = await call_structured(
            "notes",
            prompts.SYSTEM_REMEDIAL,
            prompts.remedial_user_message(state["topic"], state["wrong_answers"]),
            RemedialNotes,
            used=used,
        )
    except AIError as exc:
        return {"notes": None, **_ai_failure("notes", exc)}
    return {
        "notes": notes.model_dump(),
        "models": {"notes": used.get("model") or configured_model("notes")},
    }


def validate_remedial(state: RemedialState) -> dict[str, Any]:
    """Plain code: validate the notes again."""
    notes = state.get("notes")
    if notes is None:
        return {"failed": ["notes"], "checks": {"schema": "missing"}}
    try:
        RemedialNotes.model_validate(notes)
    except ValidationError as exc:
        return {"failed": ["notes"], "checks": {"schema": f"invalid ({exc.error_count()} problems)"}}
    return {"checks": {"schema": "ok"}}


async def review_remedial(state: RemedialState) -> dict[str, Any]:
    """AI review: correct, on topic, and the check questions have one right answer."""
    notes = state.get("notes")
    if notes is None:
        return {}
    try:
        result = await call_structured(
            "review",
            prompts.SYSTEM_REMEDIAL_REVIEW,
            prompts.remedial_review_user_message(state["topic"], state["wrong_answers"], notes),
            RemedialReviewOutput,
        )
    except AIError as exc:
        return {**_ai_failure("review", exc), "checks": {"review": "error"}}
    checks = {"review": {"ok": result.ok, "issues": result.issues}}
    if result.ok:
        return {"checks": checks, "models": {"review": configured_model("review")}}
    return {
        "checks": checks,
        "failed": ["notes"],
        "errors": ["review: " + issue for issue in result.issues]
        or ["review: the reviewer rejected the remedial notes"],
    }


def _reason(state: RemedialState) -> str:
    error = first_error(state.get("ai_errors") or [], ("notes", "review"))
    return str(error["reason"]) if error is not None else "review_rejected"


def route_remedial(state: RemedialState) -> dict[str, Any]:
    if not state.get("failed"):
        return {"status": "approved", "message": "The remedial notes passed review."}
    if state.get("ai_failed") or state.get("notes") is None:
        # The AI never produced notes; retrying right away will not help.
        return {
            "status": "failed",
            "reason": _reason(state),
            "message": "The AI could not write the remedial notes.",
        }
    if state.get("retries", 0) >= get_settings().max_retries:
        return {
            "status": "fallback",
            "reason": _reason(state),
            "message": "The reviewer did not accept the remedial notes, so they were saved as fallback.",
        }
    return {
        "status": "retrying",
        "retries": state.get("retries", 0) + 1,
        "failed": None,
        "ai_failed": None,
        "ai_errors": None,
    }


def save_remedial(state: RemedialState) -> dict[str, Any]:
    status = state.get("status") or "fallback"
    content_service.persist_remedial(
        state["topic"]["slug"],
        state["notes"],
        status=status,
        model_used=state.get("models", {}).get("notes"),
    )
    return {
        "reason": state.get("reason") or "",
        "message": state.get("message") or "The remedial notes were saved.",
    }


def fail_remedial(state: RemedialState) -> dict[str, Any]:
    """The AI never wrote the notes: fail the job and keep the reason code."""
    error = first_error(state.get("ai_errors") or [], ("notes", "review"))
    if error is not None:
        logger.warning(
            "remedial notes for %s failed: %s: %s",
            state["topic"]["slug"],
            error["class"],
            error["message"],
        )
    message = state.get("message") or "The AI could not write the remedial notes for this topic."
    raise AIProviderError(message, reason=error["reason"] if error is not None else None)


def _after_route(state: RemedialState) -> str:
    status = state.get("status")
    if status == "approved" or status == "fallback":
        return "save_remedial"
    if status == "failed":
        return "fail_remedial"
    return "write_remedial"


def build_remedial_graph() -> Any:
    graph = StateGraph(RemedialState)
    graph.add_node("write_remedial", write_remedial)
    graph.add_node("validate_remedial", validate_remedial)
    graph.add_node("review_remedial", review_remedial)
    graph.add_node("route_remedial", route_remedial)
    graph.add_node("save_remedial", save_remedial)
    graph.add_node("fail_remedial", fail_remedial)

    graph.add_edge(START, "write_remedial")
    graph.add_edge("write_remedial", "validate_remedial")
    graph.add_edge("validate_remedial", "review_remedial")
    graph.add_edge("review_remedial", "route_remedial")
    graph.add_conditional_edges(
        "route_remedial",
        _after_route,
        {"save_remedial": "save_remedial", "fail_remedial": "fail_remedial", "write_remedial": "write_remedial"},
    )
    graph.add_edge("save_remedial", END)
    graph.add_edge("fail_remedial", END)
    return graph.compile()


remedial_graph = build_remedial_graph()
