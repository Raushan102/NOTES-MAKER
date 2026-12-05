"""Request and response schemas for private topic quiz attempts."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class NoteQuizAttemptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: dict[str, StrictInt] = Field(min_length=1, max_length=100)
    content_version: int | None = Field(default=None, ge=1)
    idempotency_key: UUID | None = None

    @field_validator("answers")
    @classmethod
    def validate_answers(cls, value: dict[str, int]) -> dict[str, int]:
        normalized: dict[str, int] = {}
        for key, selected in value.items():
            if not key.isdigit() or (len(key) > 1 and key.startswith("0")):
                raise ValueError("Answer keys must be zero-based question indexes.")
            if isinstance(selected, bool) or selected not in range(4):
                raise ValueError("Selected option indexes must be between 0 and 3.")
            normalized[str(int(key))] = selected
        return normalized


class NoteQuizQuestionResult(BaseModel):
    index: int
    selected_option_index: int | None
    correct_option_index: int
    is_correct: bool
    explanation: str | None = None
    misunderstanding: str | None = None


class NoteQuizAttemptOut(BaseModel):
    id: int
    note_id: int
    topic_id: int
    content_version: int
    score: int
    total_questions: int
    percentage: float
    answers: dict[str, StrictInt]
    results: list[NoteQuizQuestionResult]
    created_at: datetime


class NoteRemedialQuizAttemptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: dict[str, StrictInt] = Field(min_length=1, max_length=20)
    idempotency_key: UUID | None = None

    @field_validator("answers")
    @classmethod
    def validate_answers(cls, value: dict[str, int]) -> dict[str, int]:
        normalized: dict[str, int] = {}
        for key, selected in value.items():
            if not key.isdigit() or (len(key) > 1 and key.startswith("0")):
                raise ValueError("Answer keys must be zero-based question indexes.")
            if isinstance(selected, bool) or selected not in range(4):
                raise ValueError("Selected option indexes must be between 0 and 3.")
            normalized[str(int(key))] = selected
        return normalized
