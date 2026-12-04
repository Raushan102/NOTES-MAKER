"""Short reason codes for a failed AI call, and the one-line fallback log.

A reason code is safe to return to a client: it names the kind of failure and
nothing else. The log line holds the error class and its safe message, never a
key and never raw provider text.
"""

from __future__ import annotations

import logging
from typing import Any

from app.errors import (
    AIBadKeyError,
    AIConfigurationError,
    AIError,
    AIModelNotFoundError,
    AIQuotaError,
    AIRateLimitError,
    AITimeoutError,
    AITransientError,
    AIValidationError,
    AppError,
    NoFallbackError,
)

MAX_MESSAGE_CHARS = 200


def reason_code(exc: BaseException) -> str:
    """Map an error to a short code such as rate_limited or timeout."""
    explicit = getattr(exc, "reason", None)
    if explicit:
        return str(explicit)
    if isinstance(exc, AIModelNotFoundError):
        return "model_not_found"
    if isinstance(exc, AIBadKeyError):
        return "bad_key"
    if isinstance(exc, AIConfigurationError):
        return "not_configured"
    if isinstance(exc, AIQuotaError):
        return "quota_exceeded"
    if isinstance(exc, AIRateLimitError):
        return "rate_limited"
    if isinstance(exc, AITransientError):
        return "provider_busy"
    if isinstance(exc, AITimeoutError):
        return "timeout"
    if isinstance(exc, AIValidationError):
        return "invalid_output"
    if isinstance(exc, NoFallbackError):
        return "no_seed_content"
    if isinstance(exc, AIError):
        return "provider_error"
    return "unknown"


def safe_message(exc: BaseException) -> str:
    """The error's own message, at most 200 characters.

    Only our own error classes carry text that is safe to log. Anything else
    (a raw provider or SDK error) is named by its class alone, so its text,
    which may hold a key or a long provider reply, never reaches the log.
    """
    if isinstance(exc, AppError):
        return exc.message[:MAX_MESSAGE_CHARS]
    return type(exc).__name__


def log_fallback(logger: logging.Logger, what: str, exc: BaseException) -> None:
    """One warning line: what fell back, the error class and its safe message."""
    logger.warning("%s fell back: %s: %s", what, type(exc).__name__, safe_message(exc))


def describe(exc: BaseException) -> dict[str, str]:
    """The three facts kept about a failed AI call."""
    return {"class": type(exc).__name__, "message": safe_message(exc), "reason": reason_code(exc)}


def first_error(errors: list[dict[str, Any]], order: tuple[str, ...]) -> dict[str, Any] | None:
    """The error of the first part in `order` that has one."""
    by_part: dict[str, dict[str, Any]] = {}
    for item in errors:
        by_part[str(item.get("part", ""))] = item
    for part in order:
        if part in by_part:
            return by_part[part]
    return next(iter(by_part.values()), None)
