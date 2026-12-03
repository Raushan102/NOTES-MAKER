"""GET /api/health: status, provider and model names. Never returns keys."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.config import get_settings
from app.services.limits import limiter

router = APIRouter()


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
