"""Validated task contracts shared by the orchestrator and workers."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import uuid4


class TaskStatus(StrEnum):
    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    VALIDATING = "validating"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Task:
    goal: str
    input: dict[str, Any]
    task_id: str = field(default_factory=lambda: str(uuid4()))
    parent_task_id: str | None = None
    assigned_role: str | None = None
    required_capabilities: frozenset[str] = frozenset({"text"})
    allowed_tools: frozenset[str] = frozenset()
    # Retry only when the handler is explicitly safe to execute more than once.
    retry_safe: bool = False
    status: TaskStatus = TaskStatus.CREATED
    output: Any = None
    errors: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.goal.strip():
            raise ValueError("Task goal cannot be empty")
        if not isinstance(self.input, dict):
            raise TypeError("Task input must be a dictionary")
