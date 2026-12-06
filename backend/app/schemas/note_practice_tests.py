"""Schemas for private multi-topic practice tests."""
from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class NotePracticeTestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_ids: list[StrictInt] = Field(min_length=1, max_length=20)
    idempotency_key: UUID | None = None

    @field_validator("topic_ids")
    @classmethod
    def validate_topic_ids(cls, value: list[int]) -> list[int]:
        if any(isinstance(item, bool) or item < 1 for item in value):
            raise ValueError("Topic IDs must be positive integers.")
        if len(set(value)) != len(value):
            raise ValueError("A topic can appear only once in a practice test.")
        return value


class NotePracticeTestSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answers: dict[str, StrictInt] = Field(min_length=1, max_length=100)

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
