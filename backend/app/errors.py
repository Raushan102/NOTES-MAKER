"""Application errors. Each one carries the HTTP status the API answers with.

Messages here are safe to show to a client: they never contain keys, stack
traces or user text.
"""

from __future__ import annotations


class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        # A short code that says why the AI failed, for example rate_limited.
        # It is not the HTTP code; see app/llm/reasons.py.
        self.reason = reason


class InvalidInputError(AppError):
    status_code = 400
    code = "invalid_input"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class LimitReachedError(AppError):
    status_code = 429
    code = "limit_reached"


# --- AI provider errors ----------------------------------------------------


class AIError(AppError):
    status_code = 502
    code = "ai_provider_failed"


class AIProviderError(AIError):
    """The provider call failed (network, server error, bad key, timeout)."""

    def __init__(self, message: str = "The AI provider request failed.", reason: str | None = None) -> None:
        super().__init__(message, reason)


class AITimeoutError(AIProviderError):
    def __init__(self, message: str = "The AI provider did not answer in time.") -> None:
        super().__init__(message)


class AIValidationError(AIProviderError):
    """The model returned data that did not pass validation, even after retries."""

    def __init__(self, message: str = "The AI returned an answer that did not pass validation.") -> None:
        super().__init__(message)


class AIBadKeyError(AIProviderError):
    """The provider rejected the API key."""

    def __init__(self, message: str = "The AI provider rejected the API key. Check the key in .env.") -> None:
        super().__init__(message)


class AIRateLimitError(AIError):
    """Rate limit hit. Retried with backoff; never shown to a client as is."""

    def __init__(self, message: str = "The AI provider rate limit was hit.") -> None:
        super().__init__(message)


class AITransientError(AIError):
    """Provider 5xx or connection failure. Retried with backoff, then a 502."""

    def __init__(self, message: str = "The AI provider is temporarily unavailable.") -> None:
        super().__init__(message)


class AIUnavailableError(AIError):
    """The AI cannot be used at all right now (no key, no credit, quota gone).

    A kind of AIError, so every `except AIError` in the graphs also catches it.
    """

    status_code = 503
    code = "ai_unavailable"


class AIQuotaError(AIUnavailableError):
    """Provider quota, daily limit or spending limit reached."""

    def __init__(
        self,
        message: str = "The AI provider quota is used up for now.",
        reason: str = "quota_exceeded",
    ) -> None:
        super().__init__(message, reason)


class AIConfigurationError(AIUnavailableError):
    """No key or no model name configured for the role."""

    def __init__(self, message: str = "The AI model is not configured. Check the .env file.") -> None:
        super().__init__(message)


class AIModelNotFoundError(AIConfigurationError):
    """The provider does not know the configured model name."""

    def __init__(
        self,
        message: str = "The AI provider does not know the configured model name. Check the MODEL_* settings in .env.",
    ) -> None:
        super().__init__(message)


class NoFallbackError(AppError):
    """Generation failed and there is no seed content for this topic."""

    status_code = 500
    code = "no_fallback"
