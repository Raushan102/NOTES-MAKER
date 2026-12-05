"""Private multi-topic practice tests with server-side answer checking."""
from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_user_db
from app.models import UserNote
from app.note_models import (
    NotePracticeTest,
    NoteQuizAttempt,
    NoteSyllabusVersion,
    NoteTopic,
    NoteTopicContentVersion,
    NoteTopicPlacement,
    NoteTopicQuizAnswerKey,
)
from app.schemas.note_practice_tests import NotePracticeTestCreate, NotePracticeTestSubmit
from app.services.note_learning_metrics import refresh_topic_performance

router = APIRouter(prefix="/notes", tags=["private practice tests"])


def _owned_note(db: Session, note_id: int, owner_id: str) -> UserNote:
    note = db.scalar(
        select(UserNote).where(
            UserNote.id == note_id,
            UserNote.owner_id == owner_id,
        )
    )
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    return note


def _test_out(row: NotePracticeTest) -> dict[str, Any]:
    questions = [
        {
            "index": question["index"],
            "topic_id": question["topic_id"],
            "topic_title": question["topic_title"],
            "content_version": question["content_version"],
            "stem": question["stem"],
            "options": question["options"],
            "difficulty": question["difficulty"],
        }
        for question in row.questions
    ]
    result: dict[str, Any] = {
        "id": row.id,
        "note_id": row.note_id,
        "topic_ids": row.topic_ids,
        "status": row.status,
        "questions": questions,
        "total_questions": row.total_questions,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if row.status == "submitted":
        result.update({
            "answers": row.answers,
            "score": row.score,
            "correct": row.score,
            "percentage": round(row.score * 100 / row.total_questions, 2),
            "results": row.results,
            "performance": row.performance or [],
            "weak_topics": [
                {"topic_id": item["topic_id"], "title": item["topic_title"]}
                for item in (row.performance or []) if item.get("is_weak")
            ],
            "mastered_topics": [
                {"topic_id": item["topic_id"], "title": item["topic_title"]}
                for item in (row.performance or []) if item.get("is_mastered")
            ],
            "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        })
    return result


@router.post(
    "/{note_id}/practice-tests",
    status_code=status.HTTP_201_CREATED,
)
def create_practice_test(
    note_id: int,
    payload: NotePracticeTestCreate,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    topic_ids = payload.topic_ids
    idempotency_key = str(payload.idempotency_key) if payload.idempotency_key else None
    if idempotency_key:
        existing = db.scalar(
            select(NotePracticeTest).where(
                NotePracticeTest.owner_id == user["id"],
                NotePracticeTest.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.note_id != note_id or existing.topic_ids != topic_ids:
                raise HTTPException(status_code=409, detail="This idempotency key was already used for another test.")
            return _test_out(existing)

    selected_topics = db.scalars(
        select(NoteTopic).where(
            NoteTopic.note_id == note_id,
            NoteTopic.id.in_(topic_ids),
        )
    ).all()
    topics_by_id = {topic.id: topic for topic in selected_topics}
    if len(topics_by_id) != len(topic_ids):
        raise HTTPException(status_code=404, detail="A selected topic was not found in this note.")

    syllabus = db.scalar(
        select(NoteSyllabusVersion)
        .where(
            NoteSyllabusVersion.note_id == note_id,
            NoteSyllabusVersion.parse_status == "completed",
        )
        .order_by(NoteSyllabusVersion.version.desc())
        .limit(1)
    )
    if syllabus is None:
        raise HTTPException(status_code=409, detail="Parse a syllabus before creating a practice test.")

    topics: list[NoteTopic] = []
    for topic_id in topic_ids:
        topic = topics_by_id[topic_id]
        if topic.generation_status == "archived":
            raise HTTPException(status_code=409, detail=f"Topic '{topic.title}' is archived.")
        placed = db.scalar(
            select(NoteTopicPlacement.id).where(
                NoteTopicPlacement.note_id == note_id,
                NoteTopicPlacement.syllabus_version_id == syllabus.id,
                NoteTopicPlacement.topic_id == topic_id,
            ).limit(1)
        )
        if placed is None:
            raise HTTPException(status_code=409, detail=f"Topic '{topic.title}' is not in the current syllabus.")
        if topic.content_version < 1:
            raise HTTPException(status_code=409, detail=f"Generate the notes and quiz for '{topic.title}' first.")
        topics.append(topic)

    questions: list[dict[str, Any]] = []
    for topic in topics:
        revision = db.scalar(
            select(NoteTopicContentVersion).where(
                NoteTopicContentVersion.note_id == note_id,
                NoteTopicContentVersion.topic_id == topic.id,
                NoteTopicContentVersion.version == topic.content_version,
            )
        )
        if revision is None:
            raise HTTPException(status_code=409, detail=f"Approved quiz content for '{topic.title}' is missing.")
        content = revision.content if isinstance(revision.content, dict) else {}
        question_set = content.get("questions")
        topic_questions = question_set.get("questions") if isinstance(question_set, dict) else None
        if not isinstance(topic_questions, list) or not topic_questions:
            raise HTTPException(status_code=409, detail=f"Topic '{topic.title}' has no quiz.")
        answer_key = db.scalar(
            select(NoteTopicQuizAnswerKey).where(
                NoteTopicQuizAnswerKey.note_id == note_id,
                NoteTopicQuizAnswerKey.topic_id == topic.id,
                NoteTopicQuizAnswerKey.source_content_version == topic.content_version,
                NoteTopicQuizAnswerKey.quiz_type == "topic",
            )
        )
        if answer_key is None or not isinstance(answer_key.answer_key, dict):
            raise HTTPException(status_code=409, detail=f"The quiz for '{topic.title}' is not ready for testing.")
        keys = answer_key.answer_key.get("questions")
        if not isinstance(keys, list) or len(keys) != len(topic_questions):
            raise HTTPException(status_code=409, detail=f"The quiz for '{topic.title}' has an invalid answer key.")
        for source_index, question in enumerate(topic_questions):
            options = question.get("options") if isinstance(question, dict) else None
            if (
                not isinstance(options, list)
                or len(options) != 4
                or not all(isinstance(option, str) for option in options)
            ):
                raise HTTPException(status_code=500, detail=f"The saved quiz for '{topic.title}' is invalid.")
            questions.append({
                "index": len(questions),
                "topic_id": topic.id,
                "topic_title": topic.title,
                "content_version": topic.content_version,
                "source_question_index": source_index,
                "stem": question.get("stem"),
                "options": options,
                "difficulty": question.get("difficulty"),
            })

    row = NotePracticeTest(
        owner_id=user["id"],
        note_id=note_id,
        idempotency_key=idempotency_key,
        topic_ids=topic_ids,
        questions=questions,
        status="open",
        answers={},
        results=[],
        score=0,
        total_questions=len(questions),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if idempotency_key:
            existing = db.scalar(
                select(NotePracticeTest).where(
                    NotePracticeTest.owner_id == user["id"],
                    NotePracticeTest.idempotency_key == idempotency_key,
                )
            )
            if existing is not None and existing.note_id == note_id and existing.topic_ids == topic_ids:
                return _test_out(existing)
        raise HTTPException(status_code=409, detail="The practice test changed concurrently. Please retry.") from exc
    db.refresh(row)
    return _test_out(row)


@router.get("/{note_id}/practice-tests/{test_id}")
def get_practice_test(
    note_id: int,
    test_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    row = db.scalar(
        select(NotePracticeTest).where(
            NotePracticeTest.id == test_id,
            NotePracticeTest.note_id == note_id,
            NotePracticeTest.owner_id == user["id"],
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Practice test not found.")
    return _test_out(row)


@router.post("/{note_id}/practice-tests/{test_id}/submit")
def submit_practice_test(
    note_id: int,
    test_id: int,
    payload: NotePracticeTestSubmit,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict[str, Any]:
    _owned_note(db, note_id, user["id"])
    test = db.scalar(
        select(NotePracticeTest)
        .where(
            NotePracticeTest.id == test_id,
            NotePracticeTest.note_id == note_id,
            NotePracticeTest.owner_id == user["id"],
        )
        .with_for_update()
    )
    if test is None:
        raise HTTPException(status_code=404, detail="Practice test not found.")
    if test.status == "submitted":
        return _test_out(test)

    invalid = [key for key in payload.answers if not key.isdigit() or int(key) >= test.total_questions]
    if invalid:
        raise HTTPException(status_code=400, detail="An answer references a question that does not exist.")

    key_cache: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for question in test.questions:
        identity = (question["topic_id"], question["content_version"])
        if identity in key_cache:
            continue
        key_row = db.scalar(
            select(NoteTopicQuizAnswerKey).where(
                NoteTopicQuizAnswerKey.note_id == note_id,
                NoteTopicQuizAnswerKey.topic_id == identity[0],
                NoteTopicQuizAnswerKey.source_content_version == identity[1],
                NoteTopicQuizAnswerKey.quiz_type == "topic",
            )
        )
        keys = key_row.answer_key.get("questions") if key_row and isinstance(key_row.answer_key, dict) else None
        if not isinstance(keys, list):
            raise HTTPException(status_code=409, detail="A quiz answer key is no longer available.")
        key_cache[identity] = keys

    results: list[dict[str, Any]] = []
    by_topic: dict[int, list[tuple[int, dict[str, Any]]]] = {}
    score = 0
    for question in test.questions:
        index = question["index"]
        selected = payload.answers.get(str(index))
        keys = key_cache[(question["topic_id"], question["content_version"])]
        source_index = question["source_question_index"]
        if source_index >= len(keys):
            raise HTTPException(status_code=409, detail="A quiz answer key no longer matches the test.")
        key = keys[source_index]
        correct_index = key.get("correct_index")
        misunderstandings = key.get("misunderstandings")
        if (
            isinstance(correct_index, bool)
            or not isinstance(correct_index, int)
            or correct_index not in range(4)
            or not isinstance(misunderstandings, list)
            or len(misunderstandings) != 4
        ):
            raise HTTPException(status_code=500, detail="A saved quiz answer key is invalid.")
        correct = selected is not None and selected == correct_index
        score += int(correct)
        misunderstanding = None if correct or selected is None else misunderstandings[selected]
        result = {
            "index": index,
            "topic_id": question["topic_id"],
            "topic_title": question["topic_title"],
            "content_version": question["content_version"],
            "selected_option_index": selected,
            "correct_option_index": correct_index,
            "is_correct": correct,
            "explanation": key.get("explanation"),
            "misunderstanding": misunderstanding,
        }
        results.append(result)
        by_topic.setdefault(question["topic_id"], []).append((index, result))

    performance: list[dict[str, Any]] = []
    for topic_id, entries in by_topic.items():
        topic = db.scalar(
            select(NoteTopic).where(
                NoteTopic.id == topic_id,
                NoteTopic.note_id == note_id,
            ).with_for_update()
        )
        if topic is None:
            raise HTTPException(status_code=409, detail="A test topic is no longer available.")
        version = entries[0][1]["content_version"]
        local_results = []
        local_answers: dict[str, int] = {}
        for local_index, (global_index, result) in enumerate(entries):
            local = {
                "index": local_index,
                "selected_option_index": result["selected_option_index"],
                "correct_option_index": result["correct_option_index"],
                "is_correct": result["is_correct"],
                "explanation": result["explanation"],
                "misunderstanding": result["misunderstanding"],
            }
            local_results.append(local)
            if result["selected_option_index"] is not None:
                local_answers[str(local_index)] = result["selected_option_index"]
        attempt_key = str(uuid5(NAMESPACE_URL, f"notes-maker:practice-test:{test.id}:topic:{topic_id}"))
        existing_attempt = db.scalar(
            select(NoteQuizAttempt).where(
                NoteQuizAttempt.owner_id == user["id"],
                NoteQuizAttempt.idempotency_key == attempt_key,
            )
        )
        if existing_attempt is None:
            db.add(NoteQuizAttempt(
                owner_id=user["id"],
                note_id=note_id,
                topic_id=topic_id,
                content_version=version,
                idempotency_key=attempt_key,
                answers=local_answers,
                score=sum(1 for result in local_results if result["is_correct"]),
                total_questions=len(local_results),
                results=local_results,
            ))
            db.flush()
        row = refresh_topic_performance(
            db,
            owner_id=user["id"],
            note_id=note_id,
            topic_id=topic_id,
            content_version=version,
        )
        item = {
            "topic_id": topic.id,
            "topic_title": topic.title,
            "content_version": version,
            "answers": row.answers,
            "score": round(row.score, 4),
            "is_weak": row.is_weak,
            "is_mastered": row.is_mastered,
        }
        performance.append(item)

    test.answers = payload.answers
    test.results = results
    test.performance = performance
    test.score = score
    test.status = "submitted"
    from app.models import utcnow
    test.submitted_at = utcnow()
    db.commit()
    db.refresh(test)
    return _test_out(test)


@router.get("/{note_id}/practice-tests")
def list_practice_tests(
    note_id: int,
    limit: int = Query(default=20, ge=1, le=50),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> list[dict[str, Any]]:
    _owned_note(db, note_id, user["id"])
    rows = db.scalars(
        select(NotePracticeTest)
        .where(
            NotePracticeTest.owner_id == user["id"],
            NotePracticeTest.note_id == note_id,
        )
        .order_by(NotePracticeTest.created_at.desc(), NotePracticeTest.id.desc())
        .limit(limit)
    ).all()
    return [_test_out(row) for row in rows]
