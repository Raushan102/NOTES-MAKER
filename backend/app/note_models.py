"""Private, versioned hierarchy for each user's subject notes.

These tables are deliberately separate from the legacy global Topic/Content
catalog. Every hierarchy row belongs to a UserNote and is protected by the
authenticated user's ownership checks and Supabase RLS.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, String, Text, UniqueConstraint, Uuid, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import utcnow

ID_TYPE = BigInteger().with_variant(Integer, "sqlite")


class NoteSyllabusVersion(Base):
    __tablename__ = "note_syllabus_versions"
    __table_args__ = (
        UniqueConstraint("note_id", "version", name="uq_note_syllabus_version"),
        UniqueConstraint("note_id", "id", name="uq_note_syllabus_note_id"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    raw_text: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(30), default="pasted_text")
    source_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    instructions_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    parse_status: Mapped[str] = mapped_column(String(20), default="parsing")
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    parsed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NoteUnit(Base):
    __tablename__ = "note_units"
    __table_args__ = (
        UniqueConstraint("syllabus_version_id", "position", name="uq_note_unit_position"),
        UniqueConstraint("note_id", "id", name="uq_note_units_note_id"),
        UniqueConstraint("note_id", "id", "syllabus_version_id", name="uq_note_units_version_identity"),
        ForeignKeyConstraint(
            ["note_id", "syllabus_version_id"],
            ["note_syllabus_versions.note_id", "note_syllabus_versions.id"],
            ondelete="CASCADE",
            name="fk_note_units_version_same_note",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    syllabus_version_id: Mapped[int] = mapped_column(
        ForeignKey("note_syllabus_versions.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteTopic(Base):
    """Stable topic identity; syllabus versions place it in a unit separately."""

    __tablename__ = "note_topics"
    __table_args__ = (
        UniqueConstraint("note_id", "stable_key", name="uq_note_topic_stable_key"),
        UniqueConstraint("note_id", "id", name="uq_note_topics_note_id"),
        CheckConstraint(
            "generation_status IN ('pending', 'queued', 'generating', 'completed', 'failed', 'needs_update', 'archived')",
            name="ck_note_topics_generation_status",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    stable_key: Mapped[str] = mapped_column(String(180))
    title: Mapped[str] = mapped_column(String(200))
    generation_status: Mapped[str] = mapped_column(String(24), default="pending")
    content_version: Mapped[int] = mapped_column(Integer, default=0)
    generation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NoteTopicPlacement(Base):
    """A topic's position in one syllabus version; keeps old syllabus trees intact."""

    __tablename__ = "note_topic_placements"
    __table_args__ = (
        UniqueConstraint(
            "syllabus_version_id", "unit_id", "parent_placement_id", "position",
            name="uq_note_topic_placement_position",
        ),
        Index("ix_note_topic_placements_topic", "topic_id"),
        Index(
            "uq_note_topic_root_position",
            "syllabus_version_id", "unit_id", "position",
            unique=True,
            sqlite_where=text("parent_placement_id IS NULL"),
            postgresql_where=text("parent_placement_id IS NULL"),
        ),
        Index(
            "uq_note_topic_child_position",
            "syllabus_version_id", "unit_id", "parent_placement_id", "position",
            unique=True,
            sqlite_where=text("parent_placement_id IS NOT NULL"),
            postgresql_where=text("parent_placement_id IS NOT NULL"),
        ),
        UniqueConstraint("id", "note_id", "syllabus_version_id", "unit_id", name="uq_note_topic_placements_identity"),
        ForeignKeyConstraint(
            ["note_id", "syllabus_version_id"],
            ["note_syllabus_versions.note_id", "note_syllabus_versions.id"],
            ondelete="CASCADE",
            name="fk_note_placements_version_same_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "unit_id", "syllabus_version_id"],
            ["note_units.note_id", "note_units.id", "note_units.syllabus_version_id"],
            ondelete="CASCADE", name="fk_note_placements_unit_same_version",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"], ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE", name="fk_note_placements_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["parent_placement_id", "note_id", "syllabus_version_id", "unit_id"],
            ["note_topic_placements.id", "note_topic_placements.note_id", "note_topic_placements.syllabus_version_id", "note_topic_placements.unit_id"],
            ondelete="CASCADE", name="fk_note_placements_parent_same_version",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    syllabus_version_id: Mapped[int] = mapped_column(
        ForeignKey("note_syllabus_versions.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[int] = mapped_column(ForeignKey("note_units.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    parent_placement_id: Mapped[int | None] = mapped_column(
        ForeignKey("note_topic_placements.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)


class NoteTopicContentVersion(Base):
    __tablename__ = "note_topic_content_versions"
    __table_args__ = (
        UniqueConstraint("topic_id", "version", name="uq_note_topic_content_version"),
        Index("ix_note_topic_content_history", "topic_id", "version"),
        ForeignKeyConstraint(
            ["note_id", "topic_id"], ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE", name="fk_note_content_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "syllabus_version_id"],
            ["note_syllabus_versions.note_id", "note_syllabus_versions.id"],
            name="fk_note_content_syllabus_same_note",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    syllabus_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("note_syllabus_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSON)
    change_source: Mapped[str] = mapped_column(String(20), default="user")
    change_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    instructions_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    changed_by: Mapped[str] = mapped_column(Uuid(as_uuid=False))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteReadingProgress(Base):
    __tablename__ = "note_reading_progress"
    __table_args__ = (
        UniqueConstraint("owner_id", "topic_id", name="uq_note_reading_owner_topic"),
        Index("ix_note_reading_progress_owner_note", "owner_id", "note_id"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"], ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE", name="fk_note_progress_owner_same_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"], ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE", name="fk_note_progress_topic_same_note",
        ),
        CheckConstraint("percentage >= 0 AND percentage <= 100", name="ck_note_reading_progress_percentage"),
        CheckConstraint("status IN ('not_started', 'in_progress', 'completed')", name="ck_note_reading_progress_status"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    percentage: Mapped[float] = mapped_column(Float, default=0.0)
    last_section_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NoteReadingEvent(Base):
    __tablename__ = "note_reading_events"
    __table_args__ = (
        Index("ix_note_reading_events_owner_topic", "owner_id", "topic_id", "created_at"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"], ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE", name="fk_note_events_owner_same_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"], ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE", name="fk_note_events_topic_same_note",
        ),
        CheckConstraint("percentage >= 0 AND percentage <= 100", name="ck_note_reading_events_percentage"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(30), default="progress_updated")
    percentage: Mapped[float] = mapped_column(Float, default=0.0)
    section_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteGenerationJob(Base):
    """Durable generation job scoped to one owner's note and syllabus version."""

    __tablename__ = "note_generation_jobs"
    __table_args__ = (
        UniqueConstraint("id", "owner_id", "note_id", "topic_id", name="uq_note_generation_job_identity"),
        Index("ix_note_generation_jobs_owner_note", "owner_id", "note_id", "created_at"),
        Index(
            "uq_note_generation_active_topic",
            "note_id",
            "topic_id",
            unique=True,
            sqlite_where=text("status IN ('queued', 'generating')"),
            postgresql_where=text("status IN ('queued', 'generating')"),
        ),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_generation_job_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_generation_job_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "syllabus_version_id"],
            ["note_syllabus_versions.note_id", "note_syllabus_versions.id"],
            ondelete="CASCADE",
            name="fk_note_generation_job_syllabus_same_note",
        ),
        CheckConstraint(
            "status IN ('queued', 'generating', 'completed', 'failed')",
            name="ck_note_generation_job_status",
        ),
        CheckConstraint("progress >= 0 AND progress <= 100", name="ck_note_generation_job_progress"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    syllabus_version_id: Mapped[int] = mapped_column(
        ForeignKey("note_syllabus_versions.id", ondelete="CASCADE"), index=True
    )
    expected_content_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    stage: Mapped[str | None] = mapped_column(String(80), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NoteGenerationEvent(Base):
    """Persisted progress event for replayable, owner-scoped generation streams."""

    __tablename__ = "note_generation_events"
    __table_args__ = (
        Index("ix_note_generation_events_job", "job_id", "id"),
        ForeignKeyConstraint(
            ["job_id", "owner_id", "note_id", "topic_id"],
            [
                "note_generation_jobs.id",
                "note_generation_jobs.owner_id",
                "note_generation_jobs.note_id",
                "note_generation_jobs.topic_id",
            ],
            ondelete="CASCADE",
            name="fk_note_generation_event_job_scope",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("note_generation_jobs.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(20))
    stage: Mapped[str] = mapped_column(String(80))
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteQuizAttempt(Base):
    """A server-graded quiz submission tied to an immutable topic revision."""

    __tablename__ = "note_quiz_attempts"
    __table_args__ = (
        UniqueConstraint("owner_id", "idempotency_key", name="uq_note_quiz_attempt_idempotency"),
        Index("ix_note_quiz_attempts_owner_topic", "owner_id", "note_id", "topic_id", "created_at"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_quiz_attempt_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_quiz_attempt_topic_same_note",
        ),
        CheckConstraint("score >= 0 AND score <= total_questions", name="ck_note_quiz_attempt_score"),
        CheckConstraint("total_questions > 0", name="ck_note_quiz_attempt_total"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    content_version: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    answers: Mapped[dict] = mapped_column(JSON)
    score: Mapped[int] = mapped_column(Integer)
    total_questions: Mapped[int] = mapped_column(Integer)
    results: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteTopicPerformance(Base):
    """Rolling learning metrics for one owner, topic and immutable quiz revision."""

    __tablename__ = "note_topic_performance"
    __table_args__ = (
        UniqueConstraint(
            "owner_id", "note_id", "topic_id", "content_version",
            name="uq_note_topic_performance_revision",
        ),
        Index("ix_note_topic_performance_owner_note", "owner_id", "note_id"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_topic_performance_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_topic_performance_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["topic_id", "content_version"],
            ["note_topic_content_versions.topic_id", "note_topic_content_versions.version"],
            ondelete="CASCADE",
            name="fk_note_topic_performance_content_revision",
        ),
        CheckConstraint("content_version >= 1", name="ck_note_topic_performance_content_version"),
        CheckConstraint("answers >= 0", name="ck_note_topic_performance_answers"),
        CheckConstraint("score >= 0 AND score <= 1", name="ck_note_topic_performance_score"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    content_version: Mapped[int] = mapped_column(Integer)
    answers: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    is_weak: Mapped[bool] = mapped_column(Boolean, default=False)
    is_mastered: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NoteTopicRemedialVersion(Base):
    """Focused remedial material, versioned separately from the original topic notes."""

    __tablename__ = "note_topic_remedial_versions"
    __table_args__ = (
        UniqueConstraint(
            "topic_id", "source_content_version", "version",
            name="uq_note_topic_remedial_revision",
        ),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_remedial_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_remedial_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["topic_id", "source_content_version"],
            ["note_topic_content_versions.topic_id", "note_topic_content_versions.version"],
            ondelete="CASCADE",
            name="fk_note_remedial_source_revision",
        ),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    source_content_version: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)



class NoteChatMessage(Base):
    """Private Dost conversation message scoped to one note and optional topic."""

    __tablename__ = "note_chat_messages"
    __table_args__ = (
        Index("ix_note_chat_owner_note_created", "owner_id", "note_id", "created_at"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_chat_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_chat_topic_same_note",
        ),
        CheckConstraint("role IN ('user', 'assistant')", name="ck_note_chat_role"),
        CheckConstraint("length(text) BETWEEN 1 AND 8000", name="ck_note_chat_text_length"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int | None] = mapped_column(
        ForeignKey("note_topics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)



class NoteTopicQuizAnswerKey(Base):
    """Quiz keys stored in the non-PostgREST-exposed private schema."""

    __tablename__ = "note_topic_quiz_answer_keys"
    __table_args__ = (
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_quiz_key_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_quiz_key_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["topic_id", "source_content_version"],
            ["note_topic_content_versions.topic_id", "note_topic_content_versions.version"],
            ondelete="CASCADE",
            name="fk_note_quiz_key_source_revision",
        ),
        ForeignKeyConstraint(
            ["topic_id", "source_content_version", "remedial_version"],
            ["note_topic_remedial_versions.topic_id", "note_topic_remedial_versions.source_content_version", "note_topic_remedial_versions.version"],
            ondelete="CASCADE",
            name="fk_note_quiz_key_remedial_revision",
        ),
        CheckConstraint(
            "(quiz_type = 'topic' AND remedial_version IS NULL) OR "
            "(quiz_type = 'remedial' AND remedial_version IS NOT NULL)",
            name="ck_note_quiz_key_type_revision",
        ),
        Index(
            "uq_note_topic_quiz_answer_key_topic",
            "topic_id", "source_content_version",
            unique=True,
            sqlite_where=text("quiz_type = 'topic'"),
            postgresql_where=text("quiz_type = 'topic'"),
        ),
        Index(
            "uq_note_topic_quiz_answer_key_remedial",
            "topic_id", "source_content_version", "remedial_version",
            unique=True,
            sqlite_where=text("quiz_type = 'remedial'"),
            postgresql_where=text("quiz_type = 'remedial'"),
        ),
        {"schema": "private"},
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ID_TYPE, nullable=False, index=True)
    topic_id: Mapped[int] = mapped_column(ID_TYPE, nullable=False, index=True)
    source_content_version: Mapped[int] = mapped_column(Integer, nullable=False)
    quiz_type: Mapped[str] = mapped_column(String(20), nullable=False, default="topic")
    remedial_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    answer_key: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NoteRemedialQuizAttempt(Base):
    """Server-graded attempt for one immutable remedial quiz revision."""

    __tablename__ = "note_remedial_quiz_attempts"
    __table_args__ = (
        UniqueConstraint("owner_id", "idempotency_key", name="uq_note_remedial_attempt_idempotency"),
        Index("ix_note_remedial_attempt_owner_topic", "owner_id", "note_id", "topic_id", "created_at"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_remedial_attempt_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_remedial_attempt_topic_same_note",
        ),
        ForeignKeyConstraint(
            ["topic_id", "source_content_version", "remedial_version"],
            ["note_topic_remedial_versions.topic_id", "note_topic_remedial_versions.source_content_version", "note_topic_remedial_versions.version"],
            ondelete="CASCADE",
            name="fk_note_remedial_attempt_revision",
        ),
        CheckConstraint("score >= 0 AND score <= total_questions", name="ck_note_remedial_attempt_score"),
        CheckConstraint("total_questions > 0", name="ck_note_remedial_attempt_total"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    source_content_version: Mapped[int] = mapped_column(Integer, nullable=False)
    remedial_version: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    answers: Mapped[dict] = mapped_column(JSON, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    results: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NotePracticeTest(Base):
    """A multi-topic test containing only public question snapshots and submitted results."""

    __tablename__ = "note_practice_tests"
    __table_args__ = (
        UniqueConstraint("owner_id", "idempotency_key", name="uq_note_practice_test_idempotency"),
        Index("ix_note_practice_tests_owner_note", "owner_id", "note_id", "created_at"),
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_practice_test_owner_note",
        ),
        CheckConstraint("status IN ('open', 'submitted')", name="ck_note_practice_test_status"),
        CheckConstraint("total_questions > 0", name="ck_note_practice_test_total"),
        CheckConstraint("score >= 0 AND score <= total_questions", name="ck_note_practice_test_score"),
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    topic_ids: Mapped[list] = mapped_column(JSON)
    questions: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="open")
    answers: Mapped[dict] = mapped_column(JSON, default=dict)
    results: Mapped[list] = mapped_column(JSON, default=list)
    performance: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[int] = mapped_column(Integer, default=0)
    total_questions: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NoteDostEditProposal(Base):
    """Short-lived, owner-bound proposal awaiting an explicit user confirmation."""

    __tablename__ = "note_dost_edit_proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["note_id", "owner_id"],
            ["user_notes.id", "user_notes.owner_id"],
            ondelete="CASCADE",
            name="fk_note_dost_proposal_owner_note",
        ),
        ForeignKeyConstraint(
            ["note_id", "topic_id"],
            ["note_topics.note_id", "note_topics.id"],
            ondelete="CASCADE",
            name="fk_note_dost_proposal_topic_same_note",
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'expired', 'stale')",
            name="ck_note_dost_proposal_status",
        ),
        Index("ix_note_dost_proposals_owner_note", "owner_id", "note_id", "created_at"),
        {"schema": "private"},
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    expected_version: Mapped[int] = mapped_column(Integer)
    proposed_content: Mapped[dict] = mapped_column(JSON)
    change_summary: Mapped[str] = mapped_column(String(500))
    confirmation_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    resulting_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
