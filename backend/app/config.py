"""Application settings, read from environment variables and the .env file."""
from __future__ import annotations

import os
from ipaddress import ip_address
from urllib.parse import urlsplit
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = os.environ.get("NOTES_MAKER_ENV_FILE", str(BACKEND_DIR / ".env"))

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

    # Supabase Auth + PostgreSQL
    supabase_url: str = ""
    supabase_anon_key: SecretStr = SecretStr("")

    # AI provider
    model_provider: Literal["gemini", "anthropic"] = "gemini"
    google_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    model_notes: str = ""
    model_quiz: str = ""
    model_review: str = ""
    model_chat: str = ""
    model_fallback: str = ""

    # Reliability
    max_retries: int = Field(default=2, ge=0, le=5)
    llm_concurrency: int = Field(default=2, ge=1, le=8)
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    use_seed_fallback: bool = True

    # Learning rules
    weak_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    mastered_threshold: float = Field(default=0.85, ge=0.0, le=1.0)

    # Limits
    daily_generate_limit: int = Field(default=30, ge=1)
    chat_hourly_limit: int = Field(default=60, ge=1)

    # Database and local extras
    database_url: str = "sqlite:///./notes_maker.db"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    auto_load_seed: bool = False
    enable_legacy_demo_api: bool = False

    # Optional model-independent agent ecosystem integration (disabled by default)
    agent_ecosystem_enabled: bool = False
    agent_ecosystem_url: str = ""
    agent_ecosystem_service_token: SecretStr = SecretStr("")
    agent_ecosystem_timeout_seconds: float = Field(default=300.0, gt=0, le=900)

    @model_validator(mode="after")
    def _thresholds_in_order(self) -> "Settings":
        if self.weak_threshold >= self.mastered_threshold:
            raise ValueError("WEAK_THRESHOLD must be lower than MASTERED_THRESHOLD")
        if self.supabase_url and not self.supabase_url.startswith("https://"):
            raise ValueError("SUPABASE_URL must use HTTPS")
        if self.agent_ecosystem_enabled:
            parsed = urlsplit(self.agent_ecosystem_url)
            if (
                parsed.scheme not in {"https", "http"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
            ):
                raise ValueError("AGENT_ECOSYSTEM_URL must be an API origin without credentials or a path")
            if parsed.scheme != "https":
                try:
                    local = ip_address(parsed.hostname).is_loopback
                except ValueError:
                    local = parsed.hostname.lower() in {"localhost", "localhost.localdomain"}
                if not local:
                    raise ValueError("Non-local AGENT_ECOSYSTEM_URL must use HTTPS")
            if len(self.agent_ecosystem_service_token.get_secret_value()) < 32:
                raise ValueError("AGENT_ECOSYSTEM_SERVICE_TOKEN must contain at least 32 characters")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key.get_secret_value())

    def model_for(self, role: str) -> str:
        return getattr(self, ROLE_SETTINGS[role])

    def models(self) -> dict[str, str]:
        return {role: self.model_for(role) for role in ROLE_SETTINGS}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
