"""get_llm(role): the LangChain chat model for a role, from settings.

The provider (gemini or anthropic) and the model name both come from the
environment. Nothing is hard-coded, so switching from Gemini to Claude is a
change of MODEL_PROVIDER and the model names in .env.
"""

from __future__ import annotations

from typing import Any

from app.config import ROLE_SETTINGS, get_settings
from app.errors import AIConfigurationError

# Per role sampling temperature. The reviewer must be repeatable.
ROLE_TEMPERATURE: dict[str, float] = {"notes": 0.4, "quiz": 0.4, "review": 0.0, "chat": 0.6}


def get_llm(role: str, model: str | None = None) -> Any:
    """Return a LangChain chat model for `role` (notes, quiz, review, chat).

    `model` overrides the configured model name; the fallback model uses it.
    """
    if role not in ROLE_SETTINGS:
        raise ValueError(f"unknown LLM role: {role!r}")
    settings = get_settings()
    model = model or settings.model_for(role)
    if not model:
        variable = ROLE_SETTINGS[role].upper()
        raise AIConfigurationError(
            f"No model name is configured for the '{role}' role. Set {variable} in .env."
        )
    temperature = ROLE_TEMPERATURE[role]
    # Our own retry layer handles retries, so the client must not add its own.
    if settings.model_provider == "gemini":
        key = settings.google_api_key.get_secret_value()
        if not key:
            raise AIConfigurationError(
                "MODEL_PROVIDER is gemini but GOOGLE_API_KEY is empty. Set it in .env."
            )
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=key,
            temperature=temperature,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
    key = settings.anthropic_api_key.get_secret_value()
    if not key:
        raise AIConfigurationError(
            "MODEL_PROVIDER is anthropic but ANTHROPIC_API_KEY is empty. Set it in .env."
        )
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=model,
        anthropic_api_key=key,
        temperature=temperature,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )


def model_name(llm: Any, role: str) -> str:
    """The model string to log for a chat model instance."""
    name = getattr(llm, "model", None) or getattr(llm, "model_name", None)
    return str(name or get_settings().model_for(role) or "unknown")


def configured_model(role: str) -> str:
    """'provider/model' as configured, for the content's model_used column."""
    settings = get_settings()
    return f"{settings.model_provider}/{settings.model_for(role) or 'unset'}"
