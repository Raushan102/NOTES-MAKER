import asyncio

import pytest

from agent_ecosystem.acquisition import SearchRequest, SearchResult
from agent_ecosystem.search_registry import (
    MultiSearchProvider,
    SearchProviderConfigurationError,
    SearchProviderRegistry,
    SearchRoutingConfig,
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


def test_search_routing_config_loads_toml_and_builds_registered_provider_router(tmp_path):
    path = tmp_path / "research.toml"
    path.write_text(
        '[search]\\nproviders = ["wiki", "papers"]\\ntimeout_seconds = 8.5\\nmax_concurrency = 2\\n',
        encoding="utf-8",
    )
    config = SearchRoutingConfig.from_toml(path)
    registry = SearchProviderRegistry({
        "wiki": FakeProvider(),
        "papers": FakeProvider(),
    })
    router = config.build(registry)

    assert router.provider_order == ("wiki", "papers")
    assert router.timeout_seconds == 8.5


def test_search_routing_config_rejects_unregistered_providers(tmp_path):
    path = tmp_path / "research.toml"
    path.write_text('[search]\\nproviders = ["not-registered"]\\n', encoding="utf-8")
    config = SearchRoutingConfig.from_toml(path)
    with pytest.raises(SearchProviderConfigurationError, match="not registered"):
        config.build(SearchProviderRegistry())
