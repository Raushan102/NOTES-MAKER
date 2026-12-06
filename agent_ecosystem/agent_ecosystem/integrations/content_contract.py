"""Strict NOTES-MAKER topic-generation output contract.

Keep this boundary aligned with backend/app/schemas/note_generation.py.
The backend remains the source of truth; this mirror prevents invalid model
output from reaching the persistence API.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class GeneratedSection(_StrictModel):
    heading: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=10, max_length=1500)
    example: str | None = Field(default=None, max_length=600)
    # Nested visual payloads are validated again by the NOTES-MAKER API,
    # which owns the canonical SVG allow-list and URL attribution policy.
    visuals: list[dict[str, Any]] = Field(default_factory=list, max_length=2)


class GeneratedNotes(_StrictModel):
    title: str = Field(min_length=2, max_length=160)
    sections: list[GeneratedSection] = Field(min_length=3, max_length=7)
    key_points: list[str] = Field(min_length=3, max_length=7)


class GeneratedOption(_StrictModel):
    text: str = Field(min_length=1, max_length=300)
    misunderstanding: str | None = Field(default=None, max_length=400)


class GeneratedQuestion(_StrictModel):
    stem: str = Field(min_length=5, max_length=500)
    options: list[GeneratedOption] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=5, max_length=700)
    difficulty: Literal["easy", "medium", "hard"]

    @model_validator(mode="after")
    def options_must_be_distinct(self) -> "GeneratedQuestion":
        normalized = [option.text.strip().casefold() for option in self.options]
        if len(set(normalized)) != 4:
            raise ValueError("the four quiz options must be distinct")
        return self


class GeneratedQuestionSet(_StrictModel):
    questions: list[GeneratedQuestion] = Field(min_length=5, max_length=5)


class GeneratedQualityCheck(_StrictModel):
    notes_ok: bool
    questions_ok: bool
    issues: list[str] = Field(default_factory=list, max_length=12)


class GeneratedTopicContent(_StrictModel):
    notes: GeneratedNotes
    questions: GeneratedQuestionSet
    quality_check: GeneratedQualityCheck

    @model_validator(mode="after")
    def require_approved_quality_check(self) -> "GeneratedTopicContent":
        if not self.quality_check.notes_ok or not self.quality_check.questions_ok:
            details = "; ".join(self.quality_check.issues[:5])
            raise ValueError(
                "independent quality review did not approve notes and quiz"
                + (f": {details}" if details else "")
            )
        return self


def validate_generated_content(value: Any) -> dict[str, Any]:
    """Validate and normalize one complete generated topic revision."""
    try:
        validated = GeneratedTopicContent.model_validate(value)
    except ValidationError as exc:
        summary = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()[:8]
        )
        raise ValueError(summary or "content does not match the NOTES-MAKER schema") from exc
    return validated.model_dump(mode="json")
