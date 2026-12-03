"""Content service: build lessons from tracers, read content, save versions.

All database writes for generated content go through here, so every version is
recorded in content_versions and the questions table stays in step with the
'questions' content.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.errors import InvalidInputError, NoFallbackError, NotFoundError
from app.models import CONTENT_KINDS, Content, ContentVersion, Question, Topic, utcnow
from app.schemas.lesson import TraceLesson
from app.schemas.notes import (
    ContentIds,
    LessonOut,
    LessonQuestionOut,
    Notes,
    RemedialNotes,
    RemedialOut,
    TopicRef,
)
from app.schemas.topics import ContentSummary
from app.tracers.registry import get_tracer

logger = logging.getLogger("app.content")

# Called as report(stage_label, percent) while a graph runs.
Progress = Callable[[str, int], None]

# Content graph node -> (stage shown to the student, percent).
CONTENT_STAGES: dict[str, tuple[str, int]] = {
    "load_tracer": ("Running the algorithm", 8),
    "write_notes": ("Writing notes", 30),
    "write_narration": ("Writing narration", 45),
    "write_questions": ("Writing quiz", 60),
    "validate_schema": ("Checking the data", 68),
    "check_answers": ("Checking the answers", 76),
    "check_narration": ("Checking the narration", 82),
    "review": ("Reviewing", 90),
    "route": ("Deciding", 93),
    "save_approved": ("Saving", 97),
    "save_fallback": ("Saving the fallback", 97),
}

REMEDIAL_STAGES: dict[str, tuple[str, int]] = {
    "write_remedial": ("Writing remedial notes", 45),
    "validate_remedial": ("Checking the data", 65),
    "review_remedial": ("Reviewing", 85),
    "route_remedial": ("Deciding", 92),
    "save_remedial": ("Saving", 97),
}


# --- topics -----------------------------------------------------------------


def topic_by_slug(db: Session, slug: str) -> Topic:
    topic = db.scalar(select(Topic).where(Topic.slug == slug))
    if topic is None:
        raise NotFoundError(f"No topic with slug '{slug}'.")
    return topic


def topic_dict(topic: Topic) -> dict[str, Any]:
    return {
        "id": topic.id,
        "slug": topic.slug,
        "title": topic.title,
        "unit_title": topic.unit_title,
        "tracer_key": topic.tracer_key,
    }


# --- lessons from tracers ---------------------------------------------------


def build_lesson(tracer_key: str, narration: list[str] | None = None) -> dict[str, Any]:
    """Run the tracer on its sample data and return a TraceLesson as a dict.

    Without `narration` the steps have narration None, which is what the
    content graph hands to the AI.
    """
    tracer = get_tracer(tracer_key)
    if tracer is None:
        raise NotFoundError(f"No tracer is registered for '{tracer_key}'.")
    steps = tracer.trace(**tracer.default_inputs)
    texts = list(narration) if narration is not None else [None] * len(steps)
    if len(texts) != len(steps):
        raise InvalidInputError("The narration must have one entry per tracer step.")
    payload = {
        "title": tracer.title,
        "code": tracer.code,
        "steps": [dict(step, narration=text) for step, text in zip(steps, texts)],
    }
    return TraceLesson.model_validate(payload).model_dump()


def with_narration(lesson: dict[str, Any], narration: list[str]) -> dict[str, Any]:
    """Merge narration into tracer steps and validate the whole lesson."""
    if len(narration) != len(lesson["steps"]):
        raise InvalidInputError("The narration must have one entry per tracer step.")
    steps = [dict(step, narration=text) for step, text in zip(lesson["steps"], narration)]
    return TraceLesson.model_validate({**lesson, "steps": steps}).model_dump()


# --- content rows -----------------------------------------------------------


def get_content(db: Session, topic_id: int, kind: str) -> Content | None:
    return db.scalar(select(Content).where(Content.topic_id == topic_id, Content.kind == kind))


def current_content(db: Session, topic_id: int, kind: str) -> Content | None:
    """The content to show: approved, else fallback. Hidden content is skipped."""
    row = get_content(db, topic_id, kind)
    return row if row is not None and row.status != "hidden" else None


def has_approved(db: Session, topic_id: int, kind: str) -> bool:
    row = get_content(db, topic_id, kind)
    return row is not None and row.status == "approved"


def is_fully_approved(db: Session, topic: Topic) -> bool:
    """True when every kind of content this topic needs is approved."""
    kinds = ["notes", "questions"] + (["lesson"] if topic.tracer_key else [])
    return all(has_approved(db, topic.id, kind) for kind in kinds)


def question_count(db: Session, topic_id: int) -> int:
    return len(db.scalars(select(Question.id).where(Question.topic_id == topic_id)).all())


def content_summary(db: Session, topic_id: int) -> ContentSummary:
    summary: dict[str, str | None] = {}
    for kind in CONTENT_KINDS:
        row = current_content(db, topic_id, kind)
        summary[kind] = row.status if row is not None else None
    return ContentSummary(**summary)


def _sync_questions(db: Session, topic_id: int, questions: list[dict[str, Any]]) -> None:
    """Keep the questions table in step with the 'questions' content.

    A question whose stem is unchanged keeps its id, so past test answers and
    in-progress tests are not thrown away by a regeneration.
    """
    existing = {
        row.stem: row
        for row in db.scalars(select(Question).where(Question.topic_id == topic_id)).all()
    }
    kept: set[str] = set()
    for item in questions:
        row = existing.get(item["stem"])
        if row is None:
            db.add(
                Question(
                    topic_id=topic_id,
                    stem=item["stem"],
                    options=item["options"],
                    correct_index=item["correct_index"],
                    explanation=item["explanation"],
                    difficulty=item["difficulty"],
                )
            )
        else:
            row.options = item["options"]
            row.correct_index = item["correct_index"]
            row.explanation = item["explanation"]
            row.difficulty = item["difficulty"]
            kept.add(row.stem)
    for stem, row in existing.items():
        if stem not in kept:
            db.delete(row)


def save_content(
    db: Session,
    topic_id: int,
    kind: str,
    data: dict[str, Any],
    *,
    status: str,
    model_used: str | None,
    changed_by: str,
) -> Content:
    """Create or replace the current content of one kind and log the version."""
    row = get_content(db, topic_id, kind)
    if row is None:
        row = Content(
            topic_id=topic_id,
            kind=kind,
            version=1,
            data=data,
            status=status,
            model_used=model_used,
        )
        db.add(row)
        db.flush()
    else:
        row.version += 1
        row.data = data
        row.status = status
        row.model_used = model_used
        row.created_at = utcnow()
    db.add(
        ContentVersion(
            content_id=row.id,
            version=row.version,
            data=data,
            status=status,
            model_used=model_used,
            changed_by=changed_by,
        )
    )
    if kind == "questions":
        _sync_questions(db, topic_id, data.get("questions", []))
    return row


def revert_content(db: Session, content_id: int) -> Content:
    """Restore the previous version of a content row as a new version."""
    row = db.get(Content, content_id)
    if row is None:
        raise NotFoundError(f"No content with id {content_id}.")
    previous = db.scalar(
        select(ContentVersion)
        .where(ContentVersion.content_id == content_id, ContentVersion.version < row.version)
        .order_by(ContentVersion.version.desc())
        .limit(1)
    )
    if previous is None:
        raise InvalidInputError("This content has no earlier version to restore.")
    row.version += 1
    row.data = previous.data
    row.status = previous.status or row.status
    row.model_used = previous.model_used
    row.created_at = utcnow()
    db.add(
        ContentVersion(
            content_id=row.id,
            version=row.version,
            data=row.data,
            status=row.status,
            model_used=row.model_used,
            changed_by="revert",
        )
    )
    if row.kind == "questions":
        _sync_questions(db, row.topic_id, row.data.get("questions", []))
    db.commit()
    return row


# --- writing generated content ----------------------------------------------


def persist_generated(
    topic: dict[str, Any],
    notes: dict[str, Any] | None,
    lesson: dict[str, Any] | None,
    questions: list[dict[str, Any]] | None,
    *,
    status: str,
    models: dict[str, str],
) -> None:
    with SessionLocal() as db:
        if notes is not None:
            save_content(
                db, topic["id"], "notes", notes, status=status,
                model_used=models.get("notes"), changed_by="content-graph",
            )
        if lesson is not None:
            save_content(
                db, topic["id"], "lesson", lesson, status=status,
                model_used=models.get("notes"), changed_by="content-graph",
            )
        if questions:
            save_content(
                db, topic["id"], "questions", {"questions": questions}, status=status,
                model_used=models.get("quiz"), changed_by="content-graph",
            )
        db.commit()


def persist_fallback(slug: str) -> str:
    """Save the seed content for a topic. Returns 'fallback' or 'kept_approved'.

    When approved content already exists (a forced regeneration that failed),
    it is kept: a failed retry must not throw away good content.
    """
    from app.seed.load_seed import load_seed_bundle

    entry = next((item for item in load_seed_bundle() if item.slug == slug), None)
    if entry is None:
        raise NoFallbackError(
            f"Generation failed and there is no seed fallback content for topic '{slug}'."
        )
    with SessionLocal() as db:
        topic = topic_by_slug(db, slug)
        items: list[tuple[str, dict[str, Any]]] = [("notes", entry.notes)]
        if entry.lesson is not None:
            items.append(("lesson", entry.lesson))
        items.append(("questions", {"questions": entry.questions}))
        if all(has_approved(db, topic.id, kind) for kind, _ in items):
            return "kept_approved"
        for kind, data in items:
            save_content(
                db, topic.id, kind, data, status="fallback", model_used="seed",
                changed_by="seed-fallback",
            )
        db.commit()
    return "fallback"


def persist_remedial(
    slug: str, notes: dict[str, Any], *, status: str, model_used: str | None
) -> None:
    with SessionLocal() as db:
        topic = topic_by_slug(db, slug)
        save_content(
            db, topic.id, "remedial", notes, status=status,
            model_used=model_used, changed_by="remedial-graph",
        )
        db.commit()


# --- reading content for the API --------------------------------------------


def _content_and_value(
    db: Session, topic_id: int, kind: str, model: type[BaseModel]
) -> tuple[Content | None, Any | None]:
    """The current row of one kind and its validated data.

    A row whose data no longer validates is treated as missing, so one bad row
    can never take the whole lesson endpoint down.
    """
    row = current_content(db, topic_id, kind)
    if row is None:
        return None, None
    try:
        return row, model.model_validate(row.data)
    except ValidationError:
        logger.warning("content %s (%s) does not validate and is skipped", row.id, kind)
        return None, None


def lesson_payload(db: Session, topic: Topic) -> LessonOut:
    notes_row, notes = _content_and_value(db, topic.id, "notes", Notes)
    lesson_row, lesson = _content_and_value(db, topic.id, "lesson", TraceLesson)
    questions_row = current_content(db, topic.id, "questions")
    rows = db.scalars(select(Question).where(Question.topic_id == topic.id).order_by(Question.id)).all()
    return LessonOut(
        topic=TopicRef(
            slug=topic.slug,
            title=topic.title,
            unit_title=topic.unit_title,
            tracer_key=topic.tracer_key,
        ),
        notes=notes,
        lesson=lesson,
        questions=[
            LessonQuestionOut(
                id=row.id,
                stem=row.stem,
                options=row.options,
                correct_index=row.correct_index,
                explanation=row.explanation,
                difficulty=row.difficulty,
            )
            for row in rows
        ],
        content_ids=ContentIds(
            notes=notes_row.id if notes_row else None,
            lesson=lesson_row.id if lesson_row else None,
            questions=questions_row.id if questions_row else None,
        ),
        status={
            kind: row.status
            for kind, row in (
                ("notes", notes_row),
                ("lesson", lesson_row),
                ("questions", questions_row),
            )
            if row is not None
        },
        generated_by={
            kind: row.model_used
            for kind, row in (
                ("notes", notes_row),
                ("lesson", lesson_row),
                ("questions", questions_row),
            )
            if row is not None
        },
    )


def remedial_payload(db: Session, topic: Topic) -> RemedialOut | None:
    row, notes = _content_and_value(db, topic.id, "remedial", RemedialNotes)
    if row is None or notes is None:
        return None
    return RemedialOut(
        id=row.id,
        topic_slug=topic.slug,
        version=row.version,
        status=row.status,
        model_used=row.model_used,
        created_at=row.created_at,
        notes=notes,
    )


# --- running the graphs -----------------------------------------------------


async def _run_graph(graph: Any, state: dict[str, Any], stages: dict[str, tuple[str, int]], report: Progress | None) -> dict[str, Any]:
    final: dict[str, Any] = {}
    visits: dict[str, int] = {}
    async for mode, chunk in graph.astream(
        state, config={"recursion_limit": 100}, stream_mode=["updates", "values"]
    ):
        if mode == "values":
            final = chunk
        elif report is not None:
            for node in chunk:
                label, base = stages.get(node, (node, 50))
                visits[node] = visits.get(node, 0) + 1
                # A retried node moves the bar a little instead of going back.
                report(label, min(99, base + 2 * (visits[node] - 1)))
    return final


async def generate_for_topic(slug: str, report: Progress | None = None) -> dict[str, Any]:
    """Run the content graph for a topic and save the result."""
    from app.graphs.content_graph import content_graph, initial_state

    with SessionLocal() as db:
        topic = topic_dict(topic_by_slug(db, slug))
    return await _run_graph(content_graph, initial_state(topic), CONTENT_STAGES, report)


async def generate_remedial(
    slug: str, wrong_answers: list[dict[str, Any]], report: Progress | None = None
) -> dict[str, Any]:
    """Run the remedial graph for a topic and save the result."""
    from app.graphs.remedial_graph import initial_state, remedial_graph

    with SessionLocal() as db:
        topic = topic_dict(topic_by_slug(db, slug))
    return await _run_graph(
        remedial_graph, initial_state(topic, wrong_answers), REMEDIAL_STAGES, report
    )
