"""Notes as JSON (note JSON version 2): topic note, remedial note, question bank."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import notejson
from app.db import get_db
from app.errors import AppError, NotFoundError
from app.models import STUDENT_ID, Topic, TopicPerformance
from app.notejson import NoteDocument
from app.services import content as content_service
from app.services import learning

router = APIRouter()
logger = logging.getLogger("app.notes")


def _level(db: Session, topic: Topic) -> str:
    row = db.get(TopicPerformance, (STUDENT_ID, topic.id))
    return learning.level(row.answers, row.score) if row else "new"


def _checked(note: dict[str, Any], slug: str) -> dict[str, Any]:
    """Never serve a note that fails the safety check."""
    issues = notejson.verify_note(note)
    if issues:
        logger.error("note for %s failed verification: %s", slug, "; ".join(issues[:5]))
        raise AppError("The note could not be built safely. The problem was logged.", reason="invalid_output")
    return note


@router.get("/topics/{slug}/note", response_model=NoteDocument)
def get_topic_note(slug: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    topic = content_service.topic_by_slug(db, slug)
    lesson = content_service.lesson_payload(db, topic)
    if lesson.notes is None:
        raise NotFoundError(f"Topic '{slug}' has no notes yet. Call POST /api/topics/{slug}/generate first.")
    return _checked(notejson.build_topic_note(lesson, _level(db, topic)), slug)


@router.get("/topics/{slug}/question-bank", response_model=NoteDocument)
def get_question_bank(slug: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    topic = content_service.topic_by_slug(db, slug)
    lesson = content_service.lesson_payload(db, topic)
    if not lesson.questions:
        raise NotFoundError(f"Topic '{slug}' has no questions yet. Call POST /api/topics/{slug}/generate first.")
    return _checked(notejson.build_question_bank(lesson), slug)


@router.get("/topics/{slug}/remedial/note", response_model=NoteDocument)
def get_remedial_note(slug: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    topic = content_service.topic_by_slug(db, slug)
    remedial = content_service.remedial_payload(db, topic)
    if remedial is None:
        raise NotFoundError(f"Topic '{slug}' has no remedial notes yet.")
    return _checked(notejson.build_remedial_note(remedial, topic.title), slug)
