"""Private, versioned hierarchy for each user's subject notes.

These tables are deliberately separate from the legacy global Topic/Content
catalog. Every hierarchy row belongs to a UserNote and is protected by the
authenticated user's ownership checks and Supabase RLS.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text,
    UniqueConstraint, Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models import utcnow

ID_TYPE = BigInteger().with_variant(Integer, "sqlite")


class NoteSyllabusVersion(Base):
    __tablename__ = "note_syllabus_versions"
    __table_args__ = (UniqueConstraint("note_id", "version", name="uq_note_syllabus_version"),)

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
    __table_args__ = (UniqueConstraint("syllabus_version_id", "position", name="uq_note_unit_position"),)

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
    __table_args__ = (UniqueConstraint("note_id", "stable_key", name="uq_note_topic_stable_key"),)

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
    )

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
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
    __table_args__ = (Index("ix_note_reading_events_owner_topic", "owner_id", "topic_id", "created_at"),)

    id: Mapped[int] = mapped_column(ID_TYPE, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("user_notes.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("note_topics.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(30), default="progress_updated")
    percentage: Mapped[float] = mapped_column(Float, default=0.0)
    section_id: Mapped[str | None] = mapped_column(String(180), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
