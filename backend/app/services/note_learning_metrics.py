"""Learning metrics for owner-scoped note quiz attempts."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.note_models import NoteQuizAttempt, NoteTopicPerformance
from app.services import learning


def refresh_topic_performance(
    db: Session,
    *,
    owner_id: str,
    note_id: int,
    topic_id: int,
    content_version: int,
) -> NoteTopicPerformance:
    """Recompute recency-weighted performance for one immutable topic revision."""
    attempts = db.scalars(
        select(NoteQuizAttempt)
        .where(
            NoteQuizAttempt.owner_id == owner_id,
            NoteQuizAttempt.note_id == note_id,
            NoteQuizAttempt.topic_id == topic_id,
            NoteQuizAttempt.content_version == content_version,
        )
        .order_by(NoteQuizAttempt.created_at.desc(), NoteQuizAttempt.id.desc())
        .limit(10)
    ).all()
    recent_answers = [
        bool(result.get("is_correct"))
        for attempt in attempts
        for result in reversed(attempt.results or [])
        if result.get("selected_option_index") is not None
    ][:10]
    answer_count = len(recent_answers)
    score = learning.compute_score(recent_answers)
    row = db.scalar(
        select(NoteTopicPerformance).where(
            NoteTopicPerformance.owner_id == owner_id,
            NoteTopicPerformance.note_id == note_id,
            NoteTopicPerformance.topic_id == topic_id,
            NoteTopicPerformance.content_version == content_version,
        ).with_for_update()
    )
    if row is None:
        row = NoteTopicPerformance(
            owner_id=owner_id,
            note_id=note_id,
            topic_id=topic_id,
            content_version=content_version,
        )
        db.add(row)
    row.answers = answer_count
    row.score = score
    row.is_weak = learning.is_weak(answer_count, score)
    row.is_mastered = learning.is_mastered(answer_count, score)
    return row
