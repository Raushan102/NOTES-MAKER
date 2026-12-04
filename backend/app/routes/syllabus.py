"""POST /api/syllabus: pasted text -> units and topics."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter

from app.graphs.syllabus_graph import run_syllabus
from app.schemas.topics import (
    SyllabusRequest,
    SyllabusResponse,
    SyllabusTopicOut,
    SyllabusUnitOut,
)
from app.services.limits import limiter

router = APIRouter()


def _topic_out(topic: dict[str, Any]) -> SyllabusTopicOut:
    planned = topic.get("planned_date")
    return SyllabusTopicOut(
        slug=topic["slug"],
        title=topic["title"],
        unit_title=topic.get("unit_title"),
        position=topic["position"],
        prerequisites=list(topic.get("prerequisites") or []),
        tracer_key=topic.get("tracer_key"),
        planned_date=date.fromisoformat(planned) if planned else None,
        active=bool(topic.get("active", True)),
    )


@router.post("/syllabus", response_model=SyllabusResponse)
async def post_syllabus(payload: SyllabusRequest) -> SyllabusResponse:
    limiter.check_generation()
    state = await run_syllabus(payload.text, payload.deadline, payload.hours_per_week)
    return SyllabusResponse(
        syllabus_id=state.get("syllabus_id"),
        source="fallback" if state.get("source") == "fallback" else "ai",
        deadline=payload.deadline,
        hours_per_week=payload.hours_per_week,
        units=[
            SyllabusUnitOut(title=unit["title"], topics=[_topic_out(t) for t in unit["topics"]])
            for unit in state.get("units", [])
        ],
        topics=[_topic_out(topic) for topic in state.get("topics", [])],
        message=state.get("message"),
        reason=state.get("reason"),
    )
