"""Schemas for private user-owned JSON notes."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _validate_json_size(value: Any, *, maximum: int, field_name: str) -> None:
    try:
        serialized = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must contain valid JSON values.") from exc
    if len(serialized) > maximum:
        raise ValueError(f"{field_name} must not exceed {maximum} serialized characters.")


class UserNoteCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    subject: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    language: str | None = Field(default=None, min_length=2, max_length=20)
    instructions: dict[str, Any] | None = None
    note_data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _bounded_json_payloads(self) -> "UserNoteCreate":
        _validate_json_size(self.note_data, maximum=20_000, field_name="note_data")
        instructions = self.instructions
        if instructions is None and isinstance(self.note_data.get("instructions"), dict):
            instructions = self.note_data["instructions"]
        if instructions is not None:
            _validate_json_size(instructions, maximum=10_000, field_name="instructions")
        return self


class UserNoteUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    subject: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    language: str | None = Field(default=None, min_length=2, max_length=20)
    instructions: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _bounded_instructions(self) -> "UserNoteUpdate":
        if self.instructions is not None:
            _validate_json_size(self.instructions, maximum=10_000, field_name="instructions")
        return self


class UserNoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    note_data: dict[str, Any]
    created_at: datetime
    updated_at: datetime
