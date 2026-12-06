"""API schemas for structured, versioned subject notes."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, field_validator, model_validator

from app.schemas.notes import NoteVisual


_NOTE_VISUAL_ADAPTER = TypeAdapter(NoteVisual)


class NoteTopicPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    subtopics: list["NoteTopicPlan"] = Field(default_factory=list, max_length=40)


class NoteUnitPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    topics: list[NoteTopicPlan] = Field(min_length=1, max_length=40)


class NoteSyllabusPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    units: list[NoteUnitPlan] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def validate_tree_size(self) -> "NoteSyllabusPlan":
        total = 0

        def visit(topic: NoteTopicPlan, depth: int) -> None:
            nonlocal total
            total += 1
            if depth > 5:
                raise ValueError("Syllabus topic nesting cannot exceed five levels.")
            if total > 500:
                raise ValueError("A syllabus cannot contain more than 500 topics and subtopics.")
            for child in topic.subtopics:
                visit(child, depth + 1)

        for unit in self.units:
            for topic in unit.topics:
                visit(topic, 1)
        return self


NoteTopicPlan.model_rebuild()


class NoteSyllabusCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    text: str = Field(min_length=1, max_length=20_000)
    source_type: Literal["pasted_text"] = "pasted_text"
    source_name: str | None = Field(default=None, max_length=255)
    instructions: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_instruction_size(self) -> "NoteSyllabusCreate":
        if self.instructions is not None:
            try:
                encoded = json.dumps(
                    self.instructions,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError("Instructions must contain valid JSON values.") from exc
            if len(encoded) > 10_000:
                raise ValueError("Saved note instructions cannot exceed 10,000 characters.")
        return self


class NoteContentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: dict[str, Any]
    expected_version: StrictInt = Field(ge=0)
    change_source: Literal["user", "assistant", "dost", "regeneration"] = "user"
    change_summary: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_content_size(self) -> "NoteContentUpdate":
        try:
            encoded = json.dumps(
                self.content,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Topic content must contain valid JSON values.") from exc
        if len(encoded) > 100_000:
            raise ValueError("A topic content revision cannot exceed 100,000 characters.")
        if self.change_source == "dost" and not (self.change_summary or "").strip():
            raise ValueError("Dost topic edits must include an audit summary.")

        # Validate visual payloads for every writer, not only agent-generated
        # revisions. The frontend must never receive untrusted active SVG.
        notes = self.content.get("notes")
        sections = notes.get("sections") if isinstance(notes, dict) else None
        if isinstance(sections, list):
            for section in sections:
                if not isinstance(section, dict) or "visuals" not in section:
                    continue
                visuals = section["visuals"]
                if not isinstance(visuals, list) or len(visuals) > 2:
                    raise ValueError("A note section may contain at most two valid visuals.")
                for visual in visuals:
                    _NOTE_VISUAL_ADAPTER.validate_python(visual)
        return self


class NoteReadingProgressUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    percentage: float = Field(ge=0, le=100)
    status: Literal["not_started", "in_progress", "completed"] | None = None
    last_section_id: str | None = Field(default=None, max_length=180)

    @field_validator("percentage", mode="before")
    @classmethod
    def reject_boolean_percentage(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("Reading percentage must be a number, not a boolean.")
        return value

    @model_validator(mode="after")
    def validate_status_percentage(self) -> "NoteReadingProgressUpdate":
        if self.status == "completed" and self.percentage != 100:
            raise ValueError("Completed reading progress must be exactly 100 percent.")
        if self.status == "not_started" and self.percentage != 0:
            raise ValueError("Not-started reading progress must be 0 percent.")
        if self.status == "in_progress" and not 0 < self.percentage < 100:
            raise ValueError("In-progress reading must be greater than 0 and less than 100 percent.")
        return self


class NoteReadingProgressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    topic_id: int
    status: str
    percentage: float
    last_section_id: str | None = None
    last_read_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime
