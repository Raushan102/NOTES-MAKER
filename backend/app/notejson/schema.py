"""The shape of a note JSON document (version 2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal["red", "yellow", "black", "mixed"]


class NoteTopic(BaseModel):
    """One entry of the topic list: `id` is the anchor of the section in the body."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    priority: Priority = "black"


class NoteDocument(BaseModel):
    """A whole note. `body` is a list of nodes: a plain string, or a dict with
    `tag`, `attrs`, `text` or `children`, a `comment`, or an `animation` node."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[2] = 2
    title: str
    links: list[str] = Field(default_factory=list)
    css: str
    topics: list[NoteTopic] = Field(default_factory=list)
    body: list[Any]
