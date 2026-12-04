"""API schemas for structured, versioned subject notes."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class NoteTopicPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    subtopics: list["NoteTopicPlan"] = Field(default_factory=list, max_length=40)


class NoteUnitPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    topics: list[NoteTopicPlan] = Field(min_length=1, max_length=40)


class NoteSyllabusPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units: list[NoteUnitPlan] = Field(min_length=1, max_length=30)


NoteTopicPlan.model_rebuild()


class NoteSyllabusCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=20_000)
    source_type: Literal["pasted_text"] = "pasted_text"
    source_name: str | None = Field(default=None, max_length=255)
    instructions: dict[str, Any] | None = None


class NoteContentUpdate(BaseModel):
    content: dict[str, Any]
    expected_version: int = Field(ge=0)
    change_source: Literal["user", "assistant", "dost", "regeneration"] = "user"
    change_summary: str | None = Field(default=None, max_length=500)


class NoteReadingProgressUpdate(BaseModel):
    percentage: float = Field(ge=0, le=100)
    status: Literal["not_started", "in_progress", "completed"] | None = None
    last_section_id: str | None = Field(default=None, max_length=180)


class NoteReadingProgressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    topic_id: int
    status: str
    percentage: float
    last_section_id: str | None = None
    last_read_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime
