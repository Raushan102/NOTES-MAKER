"""Request and response schemas for private, note-scoped Dost chat."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class NoteChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1000)
    topic_id: int | None = Field(default=None, ge=1)


class NoteChatMessageOut(BaseModel):
    id: int
    note_id: int
    topic_id: int | None
    role: str
    text: str
    created_at: datetime


class NoteChatHistoryOut(BaseModel):
    messages: list[NoteChatMessageOut]
