"""Schemas for the Dost chat."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    topic_slug: str | None = Field(default=None, max_length=120)
    step: int | None = Field(default=None, ge=0, description="0-based index of the lesson step")


class ChatMessageOut(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    text: str
    topic_slug: str | None = None
    step: int | None = None
    created_at: datetime


class ChatHistoryOut(BaseModel):
    messages: list[ChatMessageOut]
