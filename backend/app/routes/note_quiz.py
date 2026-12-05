"""Private topic quiz submission, server-side grading and attempt history."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_user_db
from app.models import UserNote
from app.services.note_quiz_keys import restore_quiz_questions
from app.services.note_learning_metrics import refresh_topic_performance
from app.note_models import (
    NoteQuizAttempt,
    NoteSyllabusVersion,
    NoteTopic,
    NoteTopicContentVersion,
    NoteTopicPlacement,
    NoteTopicPerformance,
    NoteTopicQuizAnswerKey,
)
from app.schemas.note_quiz import NoteQuizAttemptCreate

router = APIRouter(prefix="/notes", tags=["private note quizzes"])


def _owned_note(db: Session, note_id: int, owner_id: str) -> UserNote:
    note = db.scalar(
        select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == owner_id)
    )
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    return note


def _attempt_out(row: NoteQuizAttempt) -> dict[str, Any]:
    return {
        "id": row.id,
        "note_id": row.note_id,
        "topic_id": row.topic_id,
        "content_version": row.content_version,
        "score": row.score,
        "total_questions": row.total_questions,
        "percentage": round(row.score * 100 / row.total_questions, 2),
        "answers": row.answers,
        "results": row.results,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _attempt_with_performance(db: Session, row: NoteQuizAttempt) -> dict[str, Any]:
    output = _attempt_out(row)
    performance = db.scalar(
        select(NoteTopicPerformance).where(
            NoteTopicPerformance.owner_id == row.owner_id,
            NoteTopicPerformance.note_id == row.note_id,
            NoteTopicPerformance.topic_id == row.topic_id,
            NoteTopicPerformance.content_version == row.content_version,
        )
    )
    if performance is not None:
        output["performance"] = {
            "answers": performance.answers,
            "score": round(performance.score, 4),
            "is_weak": performance.is_weak,
            "is_mastered": performance.is_mastered,
        }
    return output


def _refresh_topic_performance(
    db: Session, *, owner_id: str, note_id: int, topic_id: int, content_version: int
) -> NoteTopicPerformance:
    return refresh_topic_performance(
        db,
        owner_id=owner_id,
        note_id=note_id,
        topic_id=topic_id,
        content_version=content_version,
    )


def _load_quiz(
    db: Session, *, note_id: int, topic: NoteTopic, content_version: int | None
) -> tuple[int, list[dict[str, Any]]]:
    if content_version is None:
        syllabus = db.scalar(
            select(NoteSyllabusVersion)
            .where(
                NoteSyllabusVersion.note_id == note_id,
                NoteSyllabusVersion.parse_status == "completed",
            )
            .order_by(NoteSyllabusVersion.version.desc())
            .limit(1)
        )
        if syllabus is None or topic.generation_status == "archived":
            raise HTTPException(status_code=409, detail="This topic is not in the current syllabus.")
        placed = db.scalar(
            select(NoteTopicPlacement.id).where(
                NoteTopicPlacement.note_id == note_id,
                NoteTopicPlacement.syllabus_version_id == syllabus.id,
                NoteTopicPlacement.topic_id == topic.id,
            ).limit(1)
        )
        if placed is None:
            raise HTTPException(status_code=409, detail="This topic is not in the current syllabus.")
        selected_version = topic.content_version
    else:
        selected_version = content_version

    if selected_version < 1:
        raise HTTPException(status_code=404, detail="Quiz content not found.")
    content_row = db.scalar(
        select(NoteTopicContentVersion).where(
            NoteTopicContentVersion.note_id == note_id,
            NoteTopicContentVersion.topic_id == topic.id,
            NoteTopicContentVersion.version == selected_version,
        )
    )
    if content_row is None:
        raise HTTPException(status_code=404, detail="Quiz content version not found.")
    content = content_row.content if isinstance(content_row.content, dict) else {}
    question_set = content.get("questions")
    questions = question_set.get("questions") if isinstance(question_set, dict) else None
    if not isinstance(questions, list) or not questions:
        raise HTTPException(status_code=404, detail="This content version has no quiz.")

    private_key = db.scalar(
        select(NoteTopicQuizAnswerKey).where(
            NoteTopicQuizAnswerKey.note_id == note_id,
            NoteTopicQuizAnswerKey.topic_id == topic.id,
            NoteTopicQuizAnswerKey.source_content_version == selected_version,
            NoteTopicQuizAnswerKey.quiz_type == "topic",
        )
    )
    try:
        if private_key is not None:
            questions = restore_quiz_questions(questions, private_key.answer_key)
        elif not all(
            isinstance(question, dict) and "correct_index" in question
            for question in questions
        ):
            raise ValueError("The private quiz answer key is missing.")
        for question in questions:
            if (
                not isinstance(question, dict)
                or not isinstance(question.get("options"), list)
                or len(question["options"]) != 4
                or not isinstance(question.get("correct_index"), int)
                or isinstance(question.get("correct_index"), bool)
                or question["correct_index"] not in range(4)
                or not all(isinstance(option, dict) for option in question["options"])
            ):
                raise ValueError("The saved quiz content is invalid.")
    except ValueError as exc:
        raise HTTPException(status_code=500, detail="The saved quiz content is invalid.") from exc
    return selected_version, questions


def _grade(questions: list[dict[str, Any]], answers: dict[str, int]) -> tuple[int, list[dict[str, Any]]]:
    invalid_indexes = [key for key in answers if not key.isdigit() or int(key) >= len(questions)]
    if invalid_indexes:
        raise HTTPException(status_code=400, detail="An answer references a question that does not exist.")
    score = 0
    results: list[dict[str, Any]] = []
    for index, question in enumerate(questions):
        selected = answers.get(str(index))
        correct = question["correct_index"]
        is_correct = selected is not None and selected == correct
        score += int(is_correct)
        options = question["options"]
        selected_misunderstanding = None
        if selected is not None:
            selected_option = options[selected]
            if isinstance(selected_option, dict):
                selected_misunderstanding = selected_option.get("misunderstanding")
        results.append({
            "index": index,
            "selected_option_index": selected,
            "correct_option_index": correct,
            "is_correct": is_correct,
            "explanation": question.get("explanation"),
            "misunderstanding": None if is_correct else selected_misunderstanding,
        })
    return score, results


@router.post(
    "/{note_id}/topics/{topic_id}/quiz/attempts",
    status_code=status.HTTP_201_CREATED,
)
def submit_note_topic_quiz(
    note_id: int,
    topic_id: int,
    payload: NoteQuizAttemptCreate,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    """Grade answers privately and persist the immutable attempt result."""
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(
        select(NoteTopic).where(NoteTopic.id == topic_id, NoteTopic.note_id == note_id).with_for_update()
    )
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")

    selected_version, questions = _load_quiz(
        db, note_id=note_id, topic=topic, content_version=payload.content_version
    )
    if payload.idempotency_key is not None:
        key = str(payload.idempotency_key)
        existing = db.scalar(
            select(NoteQuizAttempt).where(
                NoteQuizAttempt.owner_id == user["id"],
                NoteQuizAttempt.idempotency_key == key,
            )
        )
        if existing is not None:
            if (
                existing.note_id != note_id
                or existing.topic_id != topic_id
                or existing.content_version != selected_version
                or existing.answers != payload.answers
            ):
                raise HTTPException(status_code=409, detail="This idempotency key was already used for another submission.")
            return _attempt_with_performance(db, existing)

    score, results = _grade(questions, payload.answers)
    row = NoteQuizAttempt(
        owner_id=user["id"],
        note_id=note_id,
        topic_id=topic_id,
        content_version=selected_version,
        idempotency_key=str(payload.idempotency_key) if payload.idempotency_key else None,
        answers=payload.answers,
        score=score,
        total_questions=len(questions),
        results=results,
    )
    db.add(row)
    db.flush()
    performance = _refresh_topic_performance(
        db,
        owner_id=user["id"],
        note_id=note_id,
        topic_id=topic_id,
        content_version=selected_version,
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if payload.idempotency_key is not None:
            existing = db.scalar(
                select(NoteQuizAttempt).where(
                    NoteQuizAttempt.owner_id == user["id"],
                    NoteQuizAttempt.idempotency_key == str(payload.idempotency_key),
                )
            )
            if (
                existing is not None
                and existing.note_id == note_id
                and existing.topic_id == topic_id
                and existing.content_version == selected_version
                and existing.answers == payload.answers
            ):
                return _attempt_with_performance(db, existing)
        raise HTTPException(status_code=409, detail="The quiz attempt could not be saved. Please retry.")
    db.refresh(row)
    return _attempt_with_performance(db, row)


@router.get("/{note_id}/topics/{topic_id}/quiz/attempts")
def list_note_topic_quiz_attempts(
    note_id: int,
    topic_id: int,
    content_version: int | None = None,
    limit: int = 20,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> list[dict[str, Any]]:
    """List this owner's saved quiz attempts, optionally for one content revision."""
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(select(NoteTopic.id).where(
        NoteTopic.id == topic_id, NoteTopic.note_id == note_id
    ))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    if content_version is not None and content_version < 1:
        raise HTTPException(status_code=400, detail="content_version must be positive.")
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 100.")
    query = select(NoteQuizAttempt).where(
        NoteQuizAttempt.owner_id == user["id"],
        NoteQuizAttempt.note_id == note_id,
        NoteQuizAttempt.topic_id == topic_id,
    )
    if content_version is not None:
        query = query.where(NoteQuizAttempt.content_version == content_version)
    rows = db.scalars(
        query.order_by(NoteQuizAttempt.created_at.desc(), NoteQuizAttempt.id.desc())
        .limit(limit)
    ).all()
    return [_attempt_with_performance(db, row) for row in rows]


@router.get("/{note_id}/topics/{topic_id}/quiz/attempts/{attempt_id}")
def get_note_topic_quiz_attempt(
    note_id: int,
    topic_id: int,
    attempt_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    row = db.scalar(
        select(NoteQuizAttempt).where(
            NoteQuizAttempt.id == attempt_id,
            NoteQuizAttempt.owner_id == user["id"],
            NoteQuizAttempt.note_id == note_id,
            NoteQuizAttempt.topic_id == topic_id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Quiz attempt not found.")
    return _attempt_out(row)



@router.get("/{note_id}/performance")
def get_note_performance(
    note_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    """Return owner-only learning metrics, separated by topic content revision."""
    note = _owned_note(db, note_id, user["id"])
    rows = db.scalars(
        select(NoteTopicPerformance)
        .where(
            NoteTopicPerformance.owner_id == user["id"],
            NoteTopicPerformance.note_id == note.id,
        )
        .order_by(NoteTopicPerformance.topic_id, NoteTopicPerformance.content_version)
    ).all()
    topics = {
        row.id: row for row in db.scalars(
            select(NoteTopic).where(NoteTopic.note_id == note.id)
        ).all()
    }
    return {
        "note_id": note.id,
        "topics": [
            {
                "topic_id": row.topic_id,
                "topic_title": topics[row.topic_id].title if row.topic_id in topics else "Archived topic",
                "content_version": row.content_version,
                "answers": row.answers,
                "score": round(row.score, 4),
                "is_weak": row.is_weak,
                "is_mastered": row.is_mastered,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
    }


@router.get("/{note_id}/topics/{topic_id}/performance")
def get_note_topic_performance(
    note_id: int,
    topic_id: int,
    content_version: int | None = None,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(
        select(NoteTopic).where(NoteTopic.id == topic_id, NoteTopic.note_id == note_id)
    )
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")
    query = select(NoteTopicPerformance).where(
        NoteTopicPerformance.owner_id == user["id"],
        NoteTopicPerformance.note_id == note_id,
        NoteTopicPerformance.topic_id == topic_id,
    )
    if content_version is not None:
        query = query.where(NoteTopicPerformance.content_version == content_version)
    rows = db.scalars(query.order_by(NoteTopicPerformance.content_version)).all()
    return {
        "note_id": note_id,
        "topic_id": topic_id,
        "topic_title": topic.title,
        "performance": [
            {
                "content_version": row.content_version,
                "answers": row.answers,
                "score": round(row.score, 4),
                "is_weak": row.is_weak,
                "is_mastered": row.is_mastered,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
    }
