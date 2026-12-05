"""Trusted bootstrap helpers for configured provider adapters."""
from __future__ import annotations

from typing import Any

from .models import ModelConfigurationError, ModelRegistry


def build_langchain_providers(
    registry: ModelRegistry,
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Build only explicitly configured LangChain providers.

    Provider credentials are read by the installed LangChain integration from
    their environment variables. The model router separately verifies that a
    configured credential variable is present before routing.
    """
    from .langchain_adapter import LangChainChatProvider

    providers: dict[str, Any] = {}
    for name, config in registry.providers.items():
        if not config.enabled or config.adapter != "langchain":
            continue
        if not config.model_provider:
            raise ModelConfigurationError(
                f"Provider '{name}' uses the LangChain adapter but has no model_provider"
            )
        providers[name] = LangChainChatProvider(
            model_provider=config.model_provider,
            timeout_seconds=timeout_seconds,
        )
    return providers
