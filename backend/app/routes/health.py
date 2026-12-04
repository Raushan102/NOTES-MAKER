"""GET /api/health and POST /api/health/ai-check. Never returns keys."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import get_settings
from app.errors import AIError
from app.llm.reasons import reason_code, safe_message
from app.llm.retry import call_structured, stream_chat
from app.services.limits import limiter

logger = logging.getLogger("app.ai")

router = APIRouter()

AI_CHECK_ROLES = ("notes", "quiz", "review", "chat")


class Ping(BaseModel):
    """The smallest structured answer a model can give."""

    ok: bool


async def _ping(role: str) -> None:
    """One tiny call with the model of `role`. Raises AIError when it fails."""
    if role == "chat":
        async for _piece in stream_chat("chat", "Reply with the single word: ok", "ping"):
            pass
        return
    await call_structured(
        role,
        'Reply with the JSON object {"ok": true} and nothing else.',
        "ping",
        Ping,
    )


@router.get("/health")
def health() -> dict[str, Any]:
    settings = get_settings()
    if settings.model_provider == "gemini":
        key_configured = bool(settings.google_api_key.get_secret_value())
    else:
        key_configured = bool(settings.anthropic_api_key.get_secret_value())
    return {
        "status": "ok",
        "provider": settings.model_provider,
        "models": settings.models(),
        "api_key_configured": key_configured,
        "seed_fallback": settings.use_seed_fallback,
        "limits": {
            "daily_generate": settings.daily_generate_limit,
            "chat_hourly": settings.chat_hourly_limit,
            "generation_left": limiter.remaining_generation(),
            "chat_left": limiter.remaining_chat(),
        },
    }


@router.post("/health/ai-check")
async def ai_check() -> dict[str, Any]:
    """Call every role once with a tiny prompt and report what happened.

    Each role is a real call to the provider and counts as one generation call
    against the daily limit. When the limit is reached the whole check stops
    with 429.
    """
    settings = get_settings()
    results: list[dict[str, Any]] = []
    for role in AI_CHECK_ROLES:
        limiter.check_generation()
        started = time.perf_counter()
        try:
            await _ping(role)
            ok, reason = True, None
        except AIError as exc:
            logger.warning(
                "ai-check %s failed: %s: %s", role, type(exc).__name__, safe_message(exc)
            )
            ok, reason = False, reason_code(exc)
        results.append(
            {
                "role": role,
                "model": settings.model_for(role),
                "ok": ok,
                "seconds": round(time.perf_counter() - started, 2),
                "reason": reason,
            }
        )
    return {
        "provider": settings.model_provider,
        "results": results,
        "generation_left": limiter.remaining_generation(),
    }
