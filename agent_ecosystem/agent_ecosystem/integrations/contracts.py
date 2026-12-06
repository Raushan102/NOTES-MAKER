"""Provider-neutral contracts for application integration boundaries."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ApplicationTaskRequest:
    application_id: str
    user_id: str
    operation: str
    payload: dict[str, Any]
    correlation_id: str


@dataclass(frozen=True)
class ApplicationTaskResult:
    status: str
    artifacts: list[dict[str, Any]]
    diagnostics: dict[str, Any]


class ApplicationAdapter(Protocol):
    async def submit(self, request: ApplicationTaskRequest) -> ApplicationTaskResult: ...
