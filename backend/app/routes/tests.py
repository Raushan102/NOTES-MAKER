"""Tests and performance: create a test, submit answers, read the scores."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import ConflictError, InvalidInputError, LimitReachedError, NotFoundError
from app.models import (
    STUDENT_ID,
    Question,
    TestAnswer,
    TestAttempt,
    Topic,
    TopicPerformance,
    utcnow,
)
from app.schemas.quiz import (
    AnswerResult,
    SubmitAnswersRequest,
    SubmitAnswersResponse,
    TestCreateRequest,
    TestOut,
    TestQuestionOut,
    TopicScore,
)
from app.schemas.topics import PerformanceOut, TopicPerformanceOut
from app.services import content as content_service
from app.services import jobs, learning

router = APIRouter()

MAX_WRONG_ANSWERS = 3


@router.post("/tests", response_model=TestOut, status_code=201)
def create_test(payload: TestCreateRequest, db: Session = Depends(get_db)) -> TestOut:
    """Start a test over the given topics. The questions carry no correct answers."""
    slugs = list(dict.fromkeys(payload.topic_slugs))
    topics = [content_service.topic_by_slug(db, slug) for slug in slugs]
    questions: list[Question] = []
    for topic in topics:
        if content_service.question_count(db, topic.id) == 0:
            raise InvalidInputError(
                f"Topic '{topic.slug}' has no quiz yet. Generate its content first."
            )
        questions.extend(
            db.scalars(select(Question).where(Question.topic_id == topic.id).order_by(Question.id)).all()
        )
    attempt = TestAttempt(student_id=STUDENT_ID, topic_ids=[topic.id for topic in topics])
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    title_of = {topic.id: topic for topic in topics}
    return TestOut(
        id=attempt.id,
        topic_slugs=slugs,
        questions=[
            TestQuestionOut(
                id=question.id,
                topic_slug=title_of[question.topic_id].slug,
                topic_title=title_of[question.topic_id].title,
                stem=question.stem,
                options=[option["text"] for option in question.options],
                difficulty=question.difficulty,
            )
            for question in questions
        ],
        started_at=attempt.started_at,
    )


@router.post("/tests/{attempt_id}/answers", response_model=SubmitAnswersResponse)
async def submit_answers(
    attempt_id: int, payload: SubmitAnswersRequest, db: Session = Depends(get_db)
) -> SubmitAnswersResponse:
    """Score a test, update the topic scores and start remedial notes for weak topics."""
    attempt = db.get(TestAttempt, attempt_id)
    if attempt is None:
        raise NotFoundError(f"No test with id {attempt_id}.")
    if attempt.finished_at is not None:
        raise InvalidInputError("This test was already submitted.")

    answered: list[tuple[Question, int, bool]] = []
    seen: set[int] = set()
    for item in payload.answers:
        if item.question_id in seen:
            raise InvalidInputError(f"Question {item.question_id} was answered twice.")
        seen.add(item.question_id)
        question = db.get(Question, item.question_id)
        if question is None or question.topic_id not in attempt.topic_ids:
            raise InvalidInputError(f"Question {item.question_id} does not belong to this test.")
        correct = item.chosen_index == question.correct_index
        db.add(
            TestAnswer(
                attempt_id=attempt.id,
                question_id=question.id,
                chosen_index=item.chosen_index,
                correct=correct,
            )
        )
        answered.append((question, item.chosen_index, correct))
    attempt.finished_at = utcnow()
    db.flush()

    topic_ids = sorted({question.topic_id for question, _, _ in answered})
    updated = [learning.update_topic_performance(db, topic_id) for topic_id in topic_ids]
    db.commit()

    topics = {topic.id: topic for topic in db.scalars(select(Topic)).all()}
    wrong_by_topic: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for question, chosen_index, correct in answered:
        if correct:
            continue
        option = question.options[chosen_index]
        wrong_by_topic[question.topic_id].append(
            {
                "stem": question.stem,
                "chosen_text": option["text"],
                "misunderstanding": option.get("misunderstanding"),
            }
        )

    remedial: dict[str, str] = {}
    remedial_job_ids: dict[str, int] = {}
    for row in updated:
        if not row.is_weak:
            continue
        slug = topics[row.topic_id].slug
        wrong = wrong_by_topic.get(row.topic_id, [])[:MAX_WRONG_ANSWERS]
        try:
            job = jobs.start_remedial_job(slug, wrong)
            remedial[slug] = "queued"
            remedial_job_ids[slug] = job.id
        except ConflictError:
            remedial[slug] = "queued"  # one is already running for this topic
        except LimitReachedError:
            remedial[slug] = "skipped_limit"
        except Exception:
            remedial[slug] = "failed"

    weak_slugs = [
        topics[row.topic_id].slug
        for row in learning.performance_rows(db)
        if row.is_weak and row.topic_id in topics
    ]
    mastered_slugs = [
        topics[row.topic_id].slug
        for row in learning.performance_rows(db)
        if learning.is_mastered(row.answers, row.score) and row.topic_id in topics
    ]
    correct_count = sum(1 for _, _, correct in answered if correct)
    return SubmitAnswersResponse(
        attempt_id=attempt.id,
        score=round(correct_count / len(answered), 4),
        correct=correct_count,
        total=len(answered),
        results=[
            AnswerResult(
                question_id=question.id,
                topic_slug=topics[question.topic_id].slug,
                chosen_index=chosen_index,
                correct_index=question.correct_index,
                correct=correct,
                explanation=question.explanation,
            )
            for question, chosen_index, correct in answered
        ],
        weak_topics=weak_slugs,
        mastered_topics=mastered_slugs,
        performance=[
            TopicScore(
                slug=topics[row.topic_id].slug,
                title=topics[row.topic_id].title,
                answers=row.answers,
                score=round(row.score, 4),
                is_weak=row.is_weak,
                is_mastered=learning.is_mastered(row.answers, row.score),
            )
            for row in updated
            if row.topic_id in topics
        ],
        remedial=remedial,
        remedial_job_ids=remedial_job_ids,
    )


@router.get("/performance", response_model=PerformanceOut)
def performance(db: Session = Depends(get_db)) -> PerformanceOut:
    topics = {topic.id: topic for topic in db.scalars(select(Topic)).all()}
    rows = [
        row
        for row in learning.performance_rows(db)
        if isinstance(row, TopicPerformance) and row.topic_id in topics
    ]
    rows.sort(key=lambda row: topics[row.topic_id].position)
    items = [
        TopicPerformanceOut(
            slug=topics[row.topic_id].slug,
            title=topics[row.topic_id].title,
            answers=row.answers,
            score=round(row.score, 4),
            is_weak=row.is_weak,
            is_mastered=learning.is_mastered(row.answers, row.score),
            active=topics[row.topic_id].active,
        )
        for row in rows
    ]
    return PerformanceOut(
        topics=items,
        weak_topics=[item.slug for item in items if item.is_weak],
        mastered_topics=[item.slug for item in items if item.is_mastered],
    )
