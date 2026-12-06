import pytest

from agent_ecosystem.acquisition import FetchedDocument, SearchResult
from agent_ecosystem.research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
    ResearchSourceRegistry,
)
from agent_ecosystem.search_catalog import (
    PolicyEnforcedSearchFetcher,
    SearchCatalog,
    SearchCatalogError,
)


class Checker:
    def __init__(self, denied=()):
        self.denied = set(denied)
        self.calls = []

    async def check(self, url):
        self.calls.append(url)
        if url in self.denied:
            return PermissionStatus.DISALLOWED, PermissionStatus.ALLOWED
        return PermissionStatus.ALLOWED, PermissionStatus.ALLOWED


class Limiter:
    def __init__(self):
        self.domains = []

    async def acquire(self, domain):
        self.domains.append(domain)


class Transport:
    def __init__(self, response_body=b"ok"):
        self.calls = []
        self.response_body = response_body

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append(url)
        return FetchedDocument(
            url=url,
            status_code=200,
            content_type="application/json",
            body=self.response_body,
            resolved_ips=("151.101.3.42",),
            connected_ip="151.101.3.42",
        )


class Provider:
    def __init__(self, results=(), error=None):
        self.results = tuple(results)
        self.error = error
        self.requests = []

    async def search(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.results


@pytest.mark.asyncio
async def test_policy_fetcher_checks_robots_terms_rate_limit_and_pinned_transport():
    policy = ResearchPolicy(
        allowed_domains=frozenset({"api.example.org"}),
        require_robots_check=True,
        require_terms_review=True,
    )
    checker = Checker()
    limiter = Limiter()
    transport = Transport()
    fetcher = PolicyEnforcedSearchFetcher(
        policy=policy,
        permission_checker=checker,
        rate_limiter=limiter,
        transport=transport,
    )

    response = await fetcher.fetch(
        "https://api.example.org/search?q=agents",
        max_bytes=1000,
        timeout_seconds=5,
    )

    assert response.status_code == 200
    assert transport.calls == ["https://api.example.org/search?q=agents"]
    assert checker.calls == transport.calls
    assert limiter.domains == ["api.example.org"]


@pytest.mark.asyncio
async def test_policy_fetcher_denies_before_network_when_robots_disallow():
    url = "https://api.example.org/search"
    policy = ResearchPolicy(
        allowed_domains=frozenset({"api.example.org"}),
        require_robots_check=True,
        require_terms_review=True,
    )
    checker = Checker(denied={url})
    transport = Transport()
    fetcher = PolicyEnforcedSearchFetcher(
        policy=policy,
        permission_checker=checker,
        rate_limiter=Limiter(),
        transport=transport,
    )

    with pytest.raises(ResearchPolicyDenied):
        await fetcher.fetch(url, max_bytes=1000, timeout_seconds=5)
    assert transport.calls == []


@pytest.mark.asyncio
async def test_catalog_registers_citations_deduplicates_and_preserves_provider():
    policy = ResearchPolicy(
        allowed_domains=frozenset({"paper.example.org"}),
        max_document_bytes=5000,
        require_robots_check=True,
        require_terms_review=True,
    )
    checker = Checker()
    registry = ResearchSourceRegistry()
    shared = SearchResult(
        url="https://paper.example.org/one",
        title="Research paper",
        snippet="A useful abstract",
        publisher="Example Journal",
        published_at="2025-01-02",
    )
    catalog = SearchCatalog(
        providers={
            "academic": Provider([shared]),
            "reference": Provider([shared, SearchResult(
                url="https://paper.example.org/two",
                title="Another paper",
                snippet="More evidence",
            )]),
        },
        policy=policy,
        permission_checker=checker,
        registry=registry,
    )

    response = await catalog.search(
        "agent orchestration", provider_names=("academic", "reference"), max_results=5,
        task_id="worker-a", parent_task_id="root-a",
    )

    assert len(response.results) == 2
    assert response.results[0].provider == "academic"
    assert response.results[0].citation_id
    assert response.results[1].url.endswith("/two")
    assert len(registry.list_sources()) == 2
    assert registry.get(response.results[0].citation_id).metadata["source_type"] == "search_result"
    assert registry.get(response.results[0].citation_id).metadata["provider"] == "academic"
    assert len(registry.list_for_task("worker-a")) == 2
    assert len(registry.list_for_task("root-a")) == 2
    assert registry.list_for_task("worker-b") == ()


@pytest.mark.asyncio
async def test_catalog_skips_disallowed_result_and_reports_provider_failures_safely():
    policy = ResearchPolicy(
        allowed_domains=frozenset({"allowed.example.org"}),
        require_robots_check=True,
        require_terms_review=True,
    )
    catalog = SearchCatalog(
        providers={
            "broken": Provider(error=RuntimeError("secret detail must not escape")),
            "other": Provider([SearchResult(
                url="https://blocked.example.org/paper", title="Blocked", snippet="x"
            )]),
        },
        policy=policy,
        permission_checker=Checker(),
    )

    response = await catalog.search("topic", provider_names=("broken", "other"))
    assert response.results == ()
    assert response.provider_errors == {"broken": "RuntimeError"}

    with pytest.raises(SearchCatalogError):
        await SearchCatalog(
            providers={"broken": Provider(error=RuntimeError())},
            policy=policy,
            permission_checker=Checker(),
        ).search("topic")


def test_catalog_rejects_unknown_or_duplicate_provider_selection():
    catalog = SearchCatalog(
        providers={"academic": Provider()},
        policy=ResearchPolicy(),
        permission_checker=Checker(),
    )
    with pytest.raises(ValueError, match="Unknown"):
        import asyncio
        asyncio.run(catalog.search("topic", provider_names=("unknown",)))
    with pytest.raises(ValueError, match="Duplicate"):
        import asyncio
        asyncio.run(catalog.search("topic", provider_names=("academic", "academic")))
