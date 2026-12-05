"""Schemas for subject-agnostic note-topic content generation."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.notes import Notes, NotesSection
from app.schemas.quiz import QuestionSet


class NoteGenerationNotes(Notes):
    """Stricter shape for generated notes than the legacy demo-note schema."""

    sections: list[NotesSection] = Field(min_length=3, max_length=7)
    key_points: list[str] = Field(min_length=3, max_length=7)


class NoteGenerationReview(BaseModel):
    """Independent quality review for generated topic notes and quiz."""

    model_config = ConfigDict(extra="forbid")

    notes_ok: bool
    questions_ok: bool
    issues: list[str] = Field(default_factory=list, max_length=12)


class NoteGeneratedContent(BaseModel):
    """One immutable content revision for a single note topic."""

    model_config = ConfigDict(extra="forbid")

    notes: NoteGenerationNotes
    questions: QuestionSet
    quality_check: NoteGenerationReview

    @model_validator(mode="after")
    def require_approved_quality_check(self) -> "NoteGeneratedContent":
        if not self.quality_check.notes_ok or not self.quality_check.questions_ok:
            details = "; ".join(self.quality_check.issues[:5])
            raise ValueError(
                "Independent quality review did not approve notes and quiz"
                + (f": {details}" if details else "")
            )
        return self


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
