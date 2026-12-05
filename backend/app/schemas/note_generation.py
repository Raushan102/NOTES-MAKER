"""Schemas for subject-agnostic note-topic content generation."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.notes import Notes
from app.schemas.quiz import QuestionSet


class NoteGenerationReview(BaseModel):
    """Independent quality review for generated topic notes and quiz."""

    model_config = ConfigDict(extra="forbid")

    notes_ok: bool
    questions_ok: bool
    issues: list[str] = Field(default_factory=list, max_length=12)


class NoteGeneratedContent(BaseModel):
    """One immutable content revision for a single note topic."""

    model_config = ConfigDict(extra="forbid")

    notes: Notes
    questions: QuestionSet
    quality_check: NoteGenerationReview


class NoteGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False


class NoteGenerationJobOut(BaseModel):
    id: int
    note_id: int
    topic_id: int
    status: str
    stage: str | None = None
    progress: int = 0
    error: str | None = None
