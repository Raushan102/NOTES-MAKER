"""Private server-graded attempts for remedial quizzes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_user_db
from app.models import UserNote
from app.note_models import NoteRemedialQuizAttempt, NoteTopic, NoteTopicQuizAnswerKey, NoteTopicRemedialVersion
from app.schemas.note_quiz import NoteRemedialQuizAttemptCreate
from app.services.note_quiz_keys import restore_quiz_questions

router = APIRouter(prefix="/notes", tags=["private remedial quizzes"])


def _owned_note(db: Session, note_id: int, owner_id: str) -> None:
    note = db.scalar(select(UserNote.id).where(
        UserNote.id == note_id, UserNote.owner_id == owner_id
    ))
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found.")


def _attempt_out(row: NoteRemedialQuizAttempt) -> dict[str, Any]:
    return {
        "id": row.id,
        "note_id": row.note_id,
        "topic_id": row.topic_id,
        "source_content_version": row.source_content_version,
        "remedial_version": row.remedial_version,
        "score": row.score,
        "total_questions": row.total_questions,
        "percentage": round(row.score * 100 / row.total_questions, 2),
        "answers": row.answers,
        "results": row.results,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post(
    "/{note_id}/topics/{topic_id}/remedial/{remedial_version}/submit",
    status_code=201,
)
def submit_remedial_quiz(
    note_id: int,
    topic_id: int,
    remedial_version: int,
    payload: NoteRemedialQuizAttemptCreate,
    content_version: int | None = Query(default=None, ge=1),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(select(NoteTopic).where(
        NoteTopic.id == topic_id, NoteTopic.note_id == note_id
    ))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    selected_content_version = content_version or topic.content_version
    remedial = db.scalar(select(NoteTopicRemedialVersion).where(
        NoteTopicRemedialVersion.note_id == note_id,
        NoteTopicRemedialVersion.topic_id == topic_id,
        NoteTopicRemedialVersion.owner_id == user["id"],
        NoteTopicRemedialVersion.source_content_version == selected_content_version,
        NoteTopicRemedialVersion.version == remedial_version,
    ))
    if remedial is None:
        raise HTTPException(status_code=404, detail="Remedial quiz not found for this content revision.")

    if payload.idempotency_key is not None:
        existing = db.scalar(select(NoteRemedialQuizAttempt).where(
            NoteRemedialQuizAttempt.owner_id == user["id"],
            NoteRemedialQuizAttempt.idempotency_key == str(payload.idempotency_key),
        ))
        if existing is not None:
            if (
                existing.note_id != note_id
                or existing.topic_id != topic_id
                or existing.remedial_version != remedial_version
                or existing.source_content_version != remedial.source_content_version
                or existing.answers != payload.answers
            ):
                raise HTTPException(status_code=409, detail="This idempotency key was already used for another submission.")
            return _attempt_out(existing)

    key_row = db.scalar(select(NoteTopicQuizAnswerKey).where(
        NoteTopicQuizAnswerKey.owner_id == user["id"],
        NoteTopicQuizAnswerKey.note_id == note_id,
        NoteTopicQuizAnswerKey.topic_id == topic_id,
        NoteTopicQuizAnswerKey.source_content_version == remedial.source_content_version,
        NoteTopicQuizAnswerKey.quiz_type == "remedial",
        NoteTopicQuizAnswerKey.remedial_version == remedial_version,
    ))
    public_content = remedial.content if isinstance(remedial.content, dict) else {}
    public_questions = public_content.get("check_questions")
    keys = key_row.answer_key if key_row is not None else None
    try:
        if not isinstance(public_questions, list) or not public_questions:
            raise ValueError("Remedial questions are missing.")
        questions = restore_quiz_questions(public_questions, keys)
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(status_code=409, detail="The remedial answer key is unavailable or invalid.") from exc

    invalid = [
        key for key in payload.answers
        if not key.isdigit() or int(key) >= len(questions)
    ]
    if invalid:
        raise HTTPException(status_code=400, detail="An answer references a question that does not exist.")

    results = []
    score = 0
    for index, question in enumerate(questions):
        selected = payload.answers.get(str(index))
        correct_index = question["correct_index"]
        correct = selected is not None and selected == correct_index
        score += int(correct)
        options = question["options"]
        results.append({
            "index": index,
            "selected_option_index": selected,
            "correct_option_index": correct_index,
            "is_correct": correct,
            "explanation": question.get("explanation"),
            "misunderstanding": (
                None if correct or selected is None
                else options[selected].get("misunderstanding")
            ),
        })

    row = NoteRemedialQuizAttempt(
        owner_id=user["id"],
        note_id=note_id,
        topic_id=topic_id,
        source_content_version=remedial.source_content_version,
        remedial_version=remedial_version,
        idempotency_key=str(payload.idempotency_key) if payload.idempotency_key else None,
        answers=payload.answers,
        score=score,
        total_questions=len(questions),
        results=results,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if payload.idempotency_key is not None:
            existing = db.scalar(select(NoteRemedialQuizAttempt).where(
                NoteRemedialQuizAttempt.owner_id == user["id"],
                NoteRemedialQuizAttempt.idempotency_key == str(payload.idempotency_key),
            ))
            if existing is not None and (
                existing.note_id == note_id
                and existing.topic_id == topic_id
                and existing.remedial_version == remedial_version
                and existing.source_content_version == remedial.source_content_version
                and existing.answers == payload.answers
            ):
                return _attempt_out(existing)
        raise HTTPException(status_code=409, detail="The remedial quiz submission changed concurrently.") from exc
    db.refresh(row)
    return _attempt_out(row)


@router.get("/{note_id}/topics/{topic_id}/remedial/{remedial_version}/attempts")
def list_remedial_quiz_attempts(
    note_id: int,
    topic_id: int,
    remedial_version: int,
    content_version: int | None = Query(default=None, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> list[dict[str, Any]]:
    """List attempts only for this owner and this exact remedial revision."""
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(select(NoteTopic.id).where(
        NoteTopic.id == topic_id, NoteTopic.note_id == note_id
    ))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    topic_row = db.scalar(select(NoteTopic).where(
        NoteTopic.id == topic_id, NoteTopic.note_id == note_id
    ))
    if topic_row is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    selected_content_version = content_version or topic_row.content_version
    remedial = db.scalar(select(NoteTopicRemedialVersion).where(
        NoteTopicRemedialVersion.note_id == note_id,
        NoteTopicRemedialVersion.topic_id == topic_id,
        NoteTopicRemedialVersion.owner_id == user["id"],
        NoteTopicRemedialVersion.source_content_version == selected_content_version,
        NoteTopicRemedialVersion.version == remedial_version,
    ))
    if remedial is None:
        raise HTTPException(status_code=404, detail="Remedial quiz not found for this content revision.")
    rows = db.scalars(
        select(NoteRemedialQuizAttempt)
        .where(
            NoteRemedialQuizAttempt.owner_id == user["id"],
            NoteRemedialQuizAttempt.note_id == note_id,
            NoteRemedialQuizAttempt.topic_id == topic_id,
            NoteRemedialQuizAttempt.source_content_version == remedial.source_content_version,
            NoteRemedialQuizAttempt.remedial_version == remedial_version,
        )
        .order_by(NoteRemedialQuizAttempt.created_at.desc(), NoteRemedialQuizAttempt.id.desc())
        .limit(limit)
    ).all()
    return [_attempt_out(row) for row in rows]


@router.get("/{note_id}/topics/{topic_id}/remedial/{remedial_version}/attempts/{attempt_id}")
def get_remedial_quiz_attempt(
    note_id: int,
    topic_id: int,
    remedial_version: int,
    attempt_id: int,
    content_version: int | None = Query(default=None, ge=1),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(select(NoteTopic).where(
        NoteTopic.id == topic_id, NoteTopic.note_id == note_id
    ))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    selected_content_version = content_version or topic.content_version
    remedial = db.scalar(select(NoteTopicRemedialVersion).where(
        NoteTopicRemedialVersion.note_id == note_id,
        NoteTopicRemedialVersion.topic_id == topic_id,
        NoteTopicRemedialVersion.owner_id == user["id"],
        NoteTopicRemedialVersion.source_content_version == selected_content_version,
        NoteTopicRemedialVersion.version == remedial_version,
    ))
    if remedial is None:
        raise HTTPException(status_code=404, detail="Remedial quiz not found for this content revision.")
    row = db.scalar(select(NoteRemedialQuizAttempt).where(
        NoteRemedialQuizAttempt.id == attempt_id,
        NoteRemedialQuizAttempt.owner_id == user["id"],
        NoteRemedialQuizAttempt.note_id == note_id,
        NoteRemedialQuizAttempt.topic_id == topic_id,
        NoteRemedialQuizAttempt.source_content_version == remedial.source_content_version,
        NoteRemedialQuizAttempt.remedial_version == remedial_version,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Remedial quiz attempt not found.")
    return _attempt_out(row)
