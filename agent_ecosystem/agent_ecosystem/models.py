"""Provider-neutral model contracts and configuration-backed routing."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence


@dataclass(frozen=True)
class ModelRequest:
    role: str
    messages: Sequence[dict[str, str]]
    required_capabilities: frozenset[str] = frozenset({"text"})
    temperature: float | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ModelResponse:
    content: str
    provider: str
    model_id: str
    usage: dict[str, int] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class ModelProvider(Protocol):
    """Adapter contract implemented by each provider integration."""

    async def generate(self, model_id: str, request: ModelRequest) -> ModelResponse: ...


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    adapter: str
    enabled: bool
    api_key_env: str | None = None


@dataclass(frozen=True)
class ModelConfig:
    key: str
    provider: str
    model_id: str
    capabilities: frozenset[str]
    context_window: int
    enabled: bool = True
    cost_tier: str = "unknown"


@dataclass(frozen=True)
class RoleConfig:
    preferred: tuple[str, ...]
    fallback: tuple[str, ...] = ()


class ModelConfigurationError(ValueError):
    pass


class ModelRegistry:
    def __init__(
        self,
        providers: dict[str, ProviderConfig],
        models: dict[str, ModelConfig],
        roles: dict[str, RoleConfig],
        default_role: str = "general",
        prefer_low_cost: bool = True,
        allow_fallback: bool = True,
    ) -> None:
        self.providers = providers
        self.models = models
        self.roles = roles
        self.default_role = default_role
        self.prefer_low_cost = prefer_low_cost
        self.allow_fallback = allow_fallback

    @classmethod
    def from_toml(cls, path: str | Path) -> "ModelRegistry":
        with Path(path).open("rb") as stream:
            raw = tomllib.load(stream)

        providers = {
            name: ProviderConfig(
                name=name,
                adapter=value["adapter"],
                enabled=bool(value.get("enabled", True)),
                api_key_env=value.get("api_key_env") or None,
            )
            for name, value in raw.get("providers", {}).items()
        }
        models = {
            name: ModelConfig(
                key=name,
                provider=value["provider"],
                model_id=value["model_id"],
                capabilities=frozenset(value.get("capabilities", ["text"])),
                context_window=int(value.get("context_window", 0)),
                enabled=bool(value.get("enabled", True)),
                cost_tier=value.get("cost_tier", "unknown"),
            )
            for name, value in raw.get("models", {}).items()
        }
        roles = {
            name: RoleConfig(
                preferred=tuple(value.get("preferred", ())),
                fallback=tuple(value.get("fallback", ())),
            )
            for name, value in raw.get("roles", {}).items()
        }
        router = raw.get("router", {})
        registry = cls(
            providers, models, roles,
            default_role=router.get("default_role", "general"),
            prefer_low_cost=bool(router.get("prefer_low_cost", True)),
            allow_fallback=bool(router.get("allow_fallback", True)),
        )
        registry.validate()
        return registry

    def validate(self) -> None:
        if self.default_role not in self.roles:
            raise ModelConfigurationError(f"Default role '{self.default_role}' is not configured")
        for model in self.models.values():
            if model.provider not in self.providers:
                raise ModelConfigurationError(
                    f"Model '{model.key}' references unknown provider '{model.provider}'"
                )
            if model.context_window < 0:
                raise ModelConfigurationError(f"Model '{model.key}' has a negative context window")
        for role_name, role in self.roles.items():
            if not role.preferred:
                raise ModelConfigurationError(f"Role '{role_name}' has no preferred models")
            for key in (*role.preferred, *role.fallback):
                if key not in self.models:
                    raise ModelConfigurationError(f"Role '{role_name}' references unknown model '{key}'")

    def candidate_keys(self, role: str) -> tuple[str, ...]:
        selected = self.roles.get(role) or self.roles.get(self.default_role)
        assert selected is not None
        return selected.preferred + (selected.fallback if self.allow_fallback else ())


class ModelRouter:
    def __init__(
        self,
        registry: ModelRegistry,
        providers: dict[str, ModelProvider],
        unavailable_providers: set[str] | None = None,
    ) -> None:
        self.registry = registry
        self.providers = providers
        self.unavailable_providers = unavailable_providers or set()

    def resolve(self, request: ModelRequest) -> tuple[ModelConfig, ModelProvider]:
        candidates = []
        for key in self.registry.candidate_keys(request.role):
            model = self.registry.models[key]
            provider_cfg = self.registry.providers[model.provider]
            provider = self.providers.get(provider_cfg.adapter)
            if not model.enabled or not provider_cfg.enabled:
                continue
            if model.provider in self.unavailable_providers or provider is None:
                continue
            if not request.required_capabilities.issubset(model.capabilities):
                continue
            if provider_cfg.api_key_env and not os.getenv(provider_cfg.api_key_env):
                continue
            candidates.append((model, provider))

        if not candidates:
            raise ModelConfigurationError(
                f"No enabled, available model satisfies role '{request.role}' "
                f"and capabilities {sorted(request.required_capabilities)}"
            )
        if self.registry.prefer_low_cost:
            tier_order = {"free": 0, "low": 1, "medium": 2, "high": 3, "unknown": 4}
            candidates.sort(key=lambda item: tier_order.get(item[0].cost_tier, 4))
        return candidates[0]

    async def generate(self, request: ModelRequest) -> ModelResponse:
        model, provider = self.resolve(request)
        return await provider.generate(model.model_id, request)
