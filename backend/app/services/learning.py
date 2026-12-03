"""Learning rules. Plain code, no AI.

A topic's score uses its last 10 answers. The newest answer has weight 1 and
every older answer is multiplied by 0.8:

    score = sum(weight * correct) / sum(weight)

Weak: at least 3 answers and score below WEAK_THRESHOLD.
Mastered: at least 5 answers and score at or above MASTERED_THRESHOLD.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import STUDENT_ID, Question, TestAnswer, TestAttempt, TopicPerformance, utcnow

WINDOW = 10
DECAY = 0.8
MIN_ANSWERS_WEAK = 3
MIN_ANSWERS_MASTERED = 5


def weights(count: int) -> list[float]:
    """Weights for `count` answers, newest first."""
    return [DECAY**age for age in range(count)]


def compute_score(results: Sequence[bool]) -> float:
    """Weighted score of the last 10 answers, newest first."""
    window = [bool(correct) for correct in list(results)[:WINDOW]]
    if not window:
        return 0.0
    total = sum(weights(len(window)))
    earned = sum(weight for weight, correct in zip(weights(len(window)), window) if correct)
    return earned / total


def is_weak(answers: int, score: float) -> bool:
    return answers >= MIN_ANSWERS_WEAK and score < get_settings().weak_threshold


def is_mastered(answers: int, score: float) -> bool:
    return answers >= MIN_ANSWERS_MASTERED and score >= get_settings().mastered_threshold


def level(answers: int, score: float) -> str:
    if answers == 0:
        return "new"
    if is_weak(answers, score):
        return "weak"
    if is_mastered(answers, score):
        return "mastered"
    return "learning"


def recent_results(db: Session, topic_id: int, student_id: str = STUDENT_ID) -> list[bool]:
    """The last 10 answers for a topic, newest first."""
    rows = db.scalars(
        select(TestAnswer)
        .join(TestAttempt, TestAnswer.attempt_id == TestAttempt.id)
        .join(Question, TestAnswer.question_id == Question.id)
        .where(TestAttempt.student_id == student_id, Question.topic_id == topic_id)
        .order_by(TestAnswer.created_at.desc(), TestAnswer.id.desc())
        .limit(WINDOW)
    ).all()
    return [row.correct for row in rows]


def update_topic_performance(
    db: Session, topic_id: int, student_id: str = STUDENT_ID
) -> TopicPerformance:
    """Recompute a topic's score from its answers. Call after every submitted test."""
    results = recent_results(db, topic_id, student_id)
    score = compute_score(results)
    row = db.get(TopicPerformance, (student_id, topic_id))
    if row is None:
        row = TopicPerformance(student_id=student_id, topic_id=topic_id)
        db.add(row)
    row.answers = len(results)
    row.score = score
    row.is_weak = is_weak(len(results), score)
    row.updated_at = utcnow()
    return row


def performance_rows(db: Session, student_id: str = STUDENT_ID) -> list[TopicPerformance]:
    return list(
        db.scalars(
            select(TopicPerformance).where(TopicPerformance.student_id == student_id)
        ).all()
    )
