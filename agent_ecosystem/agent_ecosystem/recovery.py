"""Structured failure classification and diagnostic reports."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from enum import StrEnum
from typing import Any


class FailureKind(StrEnum):
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    INVALID_CREDENTIALS = "invalid_credentials"
    INVALID_OUTPUT = "invalid_output"
    CONTEXT_LIMIT = "context_limit"
    TOOL_FAILURE = "tool_failure"
    PERMISSION_DENIED = "permission_denied"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FailureAttempt:
    component: str
    kind: FailureKind
    message: str
    recovery_action: str | None = None
    recoverable: bool = True


@dataclass
class FailureReport:
    task_id: str
    summary: str
    attempts: list[FailureAttempt] = field(default_factory=list)
    preserved_artifacts: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)

    @property
    def recoverable(self) -> bool:
        return any(attempt.recoverable for attempt in self.attempts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "summary": self.summary,
            "recoverable": self.recoverable,
            "attempts": [
                {**asdict(item), "kind": item.kind.value} for item in self.attempts
            ],
            "preserved_artifacts": self.preserved_artifacts,
            "next_steps": self.next_steps,
        }


def safe_error_message(error: BaseException) -> str:
    """Redact common credential formats before diagnostics leave the provider adapter."""
    message = str(error)
    patterns = [
        (r"(?i)(api[_ -]?key\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]"),
        (r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]"),
        (r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED_KEY]"),
        (r"\bAIza[A-Za-z0-9_-]{20,}\b", "[REDACTED_KEY]"),
    ]
    for pattern, replacement in patterns:
        message = re.sub(pattern, replacement, message)
    return message[:2000]


def classify_failure(error: BaseException) -> FailureKind:
    text = str(error).lower()
    if any(token in text for token in ("401", "invalid api key", "api key not valid", "unauthorized", "invalid credentials")):
        return FailureKind.INVALID_CREDENTIALS
    if isinstance(error, PermissionError) or any(token in text for token in ("permission denied", "403 forbidden", "access denied")):
        return FailureKind.PERMISSION_DENIED
    if any(token in text for token in ("429", "rate limit", "quota exceeded", "too many requests", "resource exhausted")):
        return FailureKind.RATE_LIMIT
    if isinstance(error, TimeoutError) or "timeout" in text or "timed out" in text:
        return FailureKind.TIMEOUT
    if any(token in text for token in ("context length", "context window", "maximum tokens")):
        return FailureKind.CONTEXT_LIMIT
    if any(token in text for token in ("invalid output", "invalid json", "schema validation", "structured output")):
        return FailureKind.INVALID_OUTPUT
    if any(token in text for token in ("unavailable", "connection refused", "503", "502", "service error")):
        return FailureKind.PROVIDER_UNAVAILABLE
    return FailureKind.UNKNOWN
