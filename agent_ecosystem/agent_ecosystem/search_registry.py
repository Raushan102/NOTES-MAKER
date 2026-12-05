"""Configurable multi-provider search registry and fan-out router.

Provider implementations are trusted bootstrap registrations. A planner may
request research, but cannot import modules, instantiate arbitrary providers,
or grant itself network access.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Mapping

from .acquisition import SearchProvider, SearchRequest, SearchResult


class SearchProviderConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class ProviderSearchFailure:
    provider: str
    error_type: str


@dataclass(frozen=True)
class SearchFanoutResult:
    results: tuple[SearchResult, ...]
    failures: tuple[ProviderSearchFailure, ...]


class SearchProviderRegistry:
    """Allow-list of provider instances created by trusted application bootstrap."""

    def __init__(self, providers: Mapping[str, SearchProvider] | None = None) -> None:
        self._providers: dict[str, SearchProvider] = {}
        for name, provider in (providers or {}).items():
            self.register(name, provider)

    def register(self, name: str, provider: SearchProvider) -> None:
        key = name.strip().lower()
        if not key or len(key) > 64 or not all(
            char.isalnum() or char in "-_" for char in key
        ):
            raise SearchProviderConfigurationError("Provider name must be a short identifier")
        if key in self._providers:
            raise SearchProviderConfigurationError(f"Search provider '{key}' is already registered")
        if not callable(getattr(provider, "search", None)):
            raise TypeError("Search provider must implement async search(request)")
        self._providers[key] = provider

    def resolve(self, name: str) -> SearchProvider:
        try:
            return self._providers[name.strip().lower()]
        except KeyError as exc:
            raise SearchProviderConfigurationError(
                f"Search provider '{name}' is not registered"
            ) from exc

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))


class MultiSearchProvider:
    """Fan out to selected trusted providers and merge duplicate URLs safely."""

    def __init__(
        self,
        *,
        registry: SearchProviderRegistry,
        provider_order: tuple[str, ...],
        timeout_seconds: float = 20.0,
        max_concurrency: int = 4,
    ) -> None:
        if not provider_order:
            raise ValueError("At least one search provider must be configured")
        if len(set(name.lower() for name in provider_order)) != len(provider_order):
            raise ValueError("Search provider order cannot contain duplicates")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")
        self.registry = registry
        self.provider_order = tuple(name.lower() for name in provider_order)
        # Resolve every configured name at startup; typos fail closed.
        for name in self.provider_order:
            self.registry.resolve(name)
        self.timeout_seconds = timeout_seconds
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def search_detailed(self, request: SearchRequest) -> SearchFanoutResult:
        async def run(name: str):
            async with self._semaphore:
                try:
                    records = await asyncio.wait_for(
                        self.registry.resolve(name).search(request),
                        timeout=self.timeout_seconds,
                    )
                    return name, records, None
                except Exception as exc:
                    return name, (), ProviderSearchFailure(
                        provider=name, error_type=type(exc).__name__
                    )

        outcomes = await asyncio.gather(*(run(name) for name in self.provider_order))
        merged: list[SearchResult] = []
        seen: set[str] = set()
        failures: list[ProviderSearchFailure] = []
        for _name, records, failure in outcomes:
            if failure is not None:
                failures.append(failure)
                continue
            for result in records:
                key = result.url.rstrip("/").casefold()
                if key in seen:
                    continue
                seen.add(key)
                merged.append(result)
                if len(merged) >= request.max_results:
                    return SearchFanoutResult(tuple(merged), tuple(failures))
        return SearchFanoutResult(tuple(merged), tuple(failures))

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        """SearchProvider-compatible convenience method; failures are isolated."""
        result = await self.search_detailed(request)
        return result.results
