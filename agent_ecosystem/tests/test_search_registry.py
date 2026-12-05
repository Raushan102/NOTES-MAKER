import asyncio

import pytest

from agent_ecosystem.acquisition import SearchRequest, SearchResult
from agent_ecosystem.search_registry import (
    MultiSearchProvider,
    SearchProviderConfigurationError,
    SearchProviderRegistry,
)


class FakeProvider:
    def __init__(self, results=(), error=None, delay=0):
        self.results = tuple(results)
        self.error = error
        self.delay = delay

    async def search(self, request):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.results


@pytest.mark.asyncio
async def test_registry_fans_out_merges_duplicates_and_preserves_priority():
    registry = SearchProviderRegistry({
        "wiki": FakeProvider([
            SearchResult("https://example.org/a", "A"),
            SearchResult("https://example.org/b", "B"),
        ]),
        "papers": FakeProvider([
            SearchResult("https://example.org/a/", "Duplicate A"),
            SearchResult("https://papers.example/c", "C"),
        ]),
    })
    router = MultiSearchProvider(
        registry=registry, provider_order=("wiki", "papers"), max_concurrency=2
    )

    result = await router.search_detailed(SearchRequest("query", max_results=5))

    assert [item.title for item in result.results] == ["A", "B", "C"]
    assert result.failures == ()


@pytest.mark.asyncio
async def test_provider_failure_isolated_and_reported():
    registry = SearchProviderRegistry({
        "broken": FakeProvider(error=TimeoutError()),
        "working": FakeProvider([SearchResult("https://example.org/ok", "OK")]),
    })
    router = MultiSearchProvider(
        registry=registry, provider_order=("broken", "working")
    )

    result = await router.search_detailed(SearchRequest("query"))

    assert [item.title for item in result.results] == ["OK"]
    assert result.failures[0].provider == "broken"
    assert result.failures[0].error_type == "TimeoutError"


@pytest.mark.asyncio
async def test_provider_timeout_does_not_block_other_providers():
    registry = SearchProviderRegistry({
        "slow": FakeProvider(delay=0.1),
        "fast": FakeProvider([SearchResult("https://example.org/ok", "OK")]),
    })
    router = MultiSearchProvider(
        registry=registry, provider_order=("slow", "fast"), timeout_seconds=0.01
    )

    result = await router.search_detailed(SearchRequest("query"))

    assert [item.title for item in result.results] == ["OK"]
    assert result.failures[0].provider == "slow"


def test_registry_rejects_duplicate_or_untrusted_provider_names():
    registry = SearchProviderRegistry({"wiki": FakeProvider()})
    with pytest.raises(SearchProviderConfigurationError, match="already registered"):
        registry.register("wiki", FakeProvider())
    with pytest.raises(SearchProviderConfigurationError, match="identifier"):
        registry.register("../shell", FakeProvider())
    with pytest.raises(SearchProviderConfigurationError, match="not registered"):
        MultiSearchProvider(registry=registry, provider_order=("not-configured",))
