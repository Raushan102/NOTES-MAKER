"""Provider-neutral model contracts and configuration-backed routing."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
import threading
from typing import Any, Protocol, Sequence

from .health import ProviderHealth
from .recovery import FailureKind, classify_failure, safe_error_message


@dataclass(frozen=True)
class ModelRequest:
    role: str
    messages: Sequence[dict[str, str]]
    required_capabilities: frozenset[str] = frozenset({"text"})
    temperature: float | None = None
    max_output_tokens: int | None = None
    # Provider-enforced JSON Schema. None preserves ordinary text generation.
    output_schema: dict[str, Any] | None = None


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
    model_provider: str | None = None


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


class ModelRoutingError(RuntimeError):
    def __init__(self, role: str, attempts: list[dict[str, str]]) -> None:
        self.role = role
        self.attempts = attempts
        super().__init__(f"All configured model candidates failed for role '{role}' ({len(attempts)} attempts)")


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
                model_provider=value.get("model_provider") or None,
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


class ModelRegistryStore:
    """Atomically reloads validated TOML when its file changes.

    Keep the configuration file writable only by trusted administrators.
    Invalid edits never replace the last known-good registry.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._registry = ModelRegistry.from_toml(self.path)
        self._mtime_ns = self.path.stat().st_mtime_ns

    def get(self) -> ModelRegistry:
        with self._lock:
            current_mtime = self.path.stat().st_mtime_ns
            if current_mtime != self._mtime_ns:
                candidate = ModelRegistry.from_toml(self.path)
                self._registry = candidate
                self._mtime_ns = current_mtime
            return self._registry

    def reload(self) -> ModelRegistry:
        with self._lock:
            candidate = ModelRegistry.from_toml(self.path)
            self._registry = candidate
            self._mtime_ns = self.path.stat().st_mtime_ns
            return self._registry


class ModelRouter:
    """Routes by logical role/capability and falls back only for recoverable failures."""

    def __init__(
        self,
        registry: ModelRegistry | ModelRegistryStore,
        providers: dict[str, ModelProvider],
        unavailable_providers: set[str] | None = None,
        health: ProviderHealth | None = None,
    ) -> None:
        self.registry_source = registry
        self.providers = providers
        self.unavailable_providers = unavailable_providers or set()
        self.health = health or ProviderHealth()

    @property
    def registry(self) -> ModelRegistry:
        if isinstance(self.registry_source, ModelRegistryStore):
            return self.registry_source.get()
        return self.registry_source

    def candidates(self, request: ModelRequest) -> list[tuple[ModelConfig, ModelProvider]]:
        registry = self.registry
        candidates = []
        for key in registry.candidate_keys(request.role):
            model = registry.models[key]
            provider_cfg = registry.providers[model.provider]
            provider = self.providers.get(model.provider)
            if not model.enabled or not provider_cfg.enabled:
                continue
            if (
                model.provider in self.unavailable_providers
                or not self.health.is_available(model.provider)
                or provider is None
            ):
                continue
            if not request.required_capabilities.issubset(model.capabilities):
                continue
            if provider_cfg.api_key_env and not os.getenv(provider_cfg.api_key_env):
                continue
            candidates.append((model, provider))

        if registry.prefer_low_cost:
            tier_order = {"free": 0, "low": 1, "medium": 2, "high": 3, "unknown": 4}
            candidates.sort(key=lambda item: tier_order.get(item[0].cost_tier, 4))
        return candidates

    def resolve(self, request: ModelRequest) -> tuple[ModelConfig, ModelProvider]:
        candidates = self.candidates(request)
        if not candidates:
            raise ModelConfigurationError(
                f"No enabled, available model satisfies role '{request.role}' "
                f"and capabilities {sorted(request.required_capabilities)}"
            )
        return candidates[0]

    async def generate(
        self,
        request: ModelRequest,
        *,
        exclude_providers: frozenset[str] = frozenset(),
    ) -> ModelResponse:
        """Generate using configured candidates, optionally excluding failed providers.

        Exclusions are used by the trusted recovery adapter to continue with
        configured fallbacks without replaying a provider already known to have failed.
        """
        candidates = [
            item for item in self.candidates(request)
            if item[0].provider not in exclude_providers
        ]
        if not candidates:
            raise ModelConfigurationError(
                f"No enabled, available model satisfies role '{request.role}' "
                f"and capabilities {sorted(request.required_capabilities)}"
            )

        attempts: list[dict[str, str]] = []
        blocked_providers: set[str] = set()
        for model, provider in candidates:
            if model.provider in blocked_providers:
                continue
            try:
                response = await provider.generate(model.model_id, request)
                self.health.record_success(model.provider)
                return ModelResponse(
                    content=response.content,
                    provider=model.provider,
                    model_id=model.model_id,
                    usage=response.usage,
                    metadata={
                        **response.metadata,
                        "model_key": model.key,
                        "fallback_used": bool(attempts),
                        "attempts_before_success": len(attempts),
                    },
                )
            except Exception as exc:
                kind = classify_failure(exc)
                attempts.append({
                    "provider": model.provider,
                    "model": model.model_id,
                    "failure_kind": kind.value,
                    "message": safe_error_message(exc),
                })
                # Credentials cannot be fixed by retrying another model on the same account.
                # A separately configured provider may still be tried.
                if kind in {FailureKind.INVALID_CREDENTIALS, FailureKind.PERMISSION_DENIED}:
                    self.health.record_permanent_failure(model.provider)
                    blocked_providers.add(model.provider)
                    continue
                if kind in {FailureKind.RATE_LIMIT, FailureKind.TIMEOUT, FailureKind.PROVIDER_UNAVAILABLE}:
                    self.health.record_transient_failure(model.provider)
                if kind not in {
                    FailureKind.RATE_LIMIT,
                    FailureKind.TIMEOUT,
                    FailureKind.PROVIDER_UNAVAILABLE,
                    FailureKind.UNKNOWN,
                }:
                    break

        raise ModelRoutingError(request.role, attempts)
