"""Trusted bootstrap helpers for configuration-driven provider adapters."""
from __future__ import annotations

from typing import Any

from .models import ModelConfigurationError, ModelRegistry, ModelRegistryStore


class ConfigDrivenProviders:
    """Lazily create/recreate provider adapters as trusted config changes.

    ModelRegistryStore validates a complete replacement before exposing it.
    This mapping notices provider configuration changes on the next router
    lookup, so adding or switching a configured provider does not require an
    agent-code change or a service restart.
    """

    def __init__(
        self,
        registry_source: ModelRegistryStore,
        *,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.registry_source = registry_source
        self.timeout_seconds = timeout_seconds
        self._instances: dict[str, tuple[tuple[Any, ...], Any]] = {}

    def get(self, name: str, default: Any = None) -> Any:
        registry = self.registry_source.get()
        config = registry.providers.get(name)
        if config is None or not config.enabled:
            self._instances.pop(name, None)
            return default
        signature = (
            config.adapter,
            config.enabled,
            config.model_provider,
            config.api_key_env,
            self.timeout_seconds,
        )
        cached = self._instances.get(name)
        if cached is not None and cached[0] == signature:
            return cached[1]
        if config.adapter != "langchain":
            raise ModelConfigurationError(
                f"Provider '{name}' uses unsupported adapter '{config.adapter}'"
            )
        if not config.model_provider:
            raise ModelConfigurationError(
                f"Provider '{name}' uses the LangChain adapter but has no model_provider"
            )
        from .langchain_adapter import LangChainChatProvider

        provider = LangChainChatProvider(
            model_provider=config.model_provider,
            timeout_seconds=self.timeout_seconds,
        )
        self._instances[name] = (signature, provider)
        return provider


def build_langchain_providers(
    registry: ModelRegistry,
    timeout_seconds: float = 60.0,
    *,
    registry_source: ModelRegistryStore | None = None,
) -> dict[str, Any] | ConfigDrivenProviders:
    """Build configured adapters, optionally tracking hot-reloaded providers.

    When registry_source is supplied, provider additions, enable/disable
    changes, and adapter/model-provider changes are applied on the next
    routing decision. Credentials remain in provider environment variables.
    """
    if registry_source is not None:
        return ConfigDrivenProviders(
            registry_source,
            timeout_seconds=timeout_seconds,
        )

    from .langchain_adapter import LangChainChatProvider

    providers: dict[str, Any] = {}
    for name, config in registry.providers.items():
        if not config.enabled:
            continue
        if config.adapter != "langchain":
            raise ModelConfigurationError(
                f"Provider '{name}' uses unsupported adapter '{config.adapter}'"
            )
        if not config.model_provider:
            raise ModelConfigurationError(
                f"Provider '{name}' uses the LangChain adapter but has no model_provider"
            )
        providers[name] = LangChainChatProvider(
            model_provider=config.model_provider,
            timeout_seconds=timeout_seconds,
        )
    return providers
