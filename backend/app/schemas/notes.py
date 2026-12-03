"""Schemas for notes, remedial notes and the lesson response."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.lesson import TraceLesson
from app.schemas.quiz import Question


class NotesSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=10, max_length=1500)
    example: str | None = Field(default=None, max_length=600)


class Notes(BaseModel):
    """What the AI returns for the notes step."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    sections: list[NotesSection] = Field(min_length=1, max_length=8)
    key_points: list[str] = Field(min_length=1, max_length=10)


class RemedialSection(NotesSection):
    purpose: Literal["misconception", "counter_example", "correct_idea"]


class RemedialNotes(BaseModel):
    """Focused notes for a weak topic: why the misunderstanding is wrong, a
    counter-example, the correct idea, and two check questions."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    sections: list[RemedialSection] = Field(min_length=3, max_length=4)
    check_questions: list[Question] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def _covers_every_purpose(self) -> "RemedialNotes":
        purposes = {section.purpose for section in self.sections}
        missing = {"misconception", "counter_example", "correct_idea"} - purposes
        if missing:
            raise ValueError("missing sections for: " + ", ".join(sorted(missing)))
        return self


class RemedialReviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    issues: list[str] = Field(default_factory=list, max_length=10)


# --- API models -----------------------------------------------------------


class TopicRef(BaseModel):
    slug: str
    title: str
    unit_title: str | None = None
    tracer_key: str | None = None


class LessonQuestionOut(Question):
    id: int


class ContentIds(BaseModel):
    notes: int | None = None
    lesson: int | None = None
    questions: int | None = None


class LessonOut(BaseModel):
    topic: TopicRef
    notes: Notes | None = None
    lesson: TraceLesson | None = None
    questions: list[LessonQuestionOut] = Field(default_factory=list)
    content_ids: ContentIds = Field(default_factory=ContentIds)
    status: dict[str, str] = Field(
        default_factory=dict, description="Status of notes, lesson and questions content"
    )
    generated_by: dict[str, str | None] = Field(default_factory=dict)


class RemedialOut(BaseModel):
    id: int
    topic_slug: str
    version: int
    status: str
    model_used: str | None = None
    created_at: datetime
    notes: RemedialNotes
