"""Application settings, read from environment variables and the .env file.

Model names are never hard-coded here. MODEL_NOTES, MODEL_QUIZ, MODEL_REVIEW
and MODEL_CHAT must be set by the operator (see .env.example and the README).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
# NOTES_MAKER_ENV_FILE="" switches the .env file off (the test suite does this
# so a developer's real keys are never read during tests).
ENV_FILE = os.environ.get("NOTES_MAKER_ENV_FILE", str(BACKEND_DIR / ".env"))

# Which settings field holds the model name for each LLM role.
ROLE_SETTINGS: dict[str, str] = {
    "notes": "model_notes",
    "quiz": "model_quiz",
    "review": "model_review",
    "chat": "model_chat",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE or None,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- AI provider -----------------------------------------------------
    model_provider: Literal["gemini", "anthropic"] = "gemini"
    google_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    model_notes: str = ""
    model_quiz: str = ""
    model_review: str = ""
    model_chat: str = ""
    # Optional second model: tried once when the first is busy or rate limited.
    model_fallback: str = ""

    # --- Reliability -----------------------------------------------------
    max_retries: int = Field(default=2, ge=0, le=5)
    llm_concurrency: int = Field(default=2, ge=1, le=8)
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    use_seed_fallback: bool = True

    # --- Learning rules --------------------------------------------------
    weak_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    mastered_threshold: float = Field(default=0.85, ge=0.0, le=1.0)

    # --- Limits ----------------------------------------------------------
    daily_generate_limit: int = Field(default=30, ge=1)
    chat_hourly_limit: int = Field(default=60, ge=1)

    # --- Local extras ----------------------------------------------------
    database_url: str = "sqlite:///./notes_maker.db"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Load the seed topics and content at startup when the database has no topics yet.
    auto_load_seed: bool = True

    @model_validator(mode="after")
    def _thresholds_in_order(self) -> "Settings":
        if self.weak_threshold >= self.mastered_threshold:
            raise ValueError("WEAK_THRESHOLD must be lower than MASTERED_THRESHOLD")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def model_for(self, role: str) -> str:
        """Return the configured model name for a role ("" when not set)."""
        return getattr(self, ROLE_SETTINGS[role])

    def models(self) -> dict[str, str]:
        return {role: self.model_for(role) for role in ROLE_SETTINGS}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
