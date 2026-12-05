"""Policy-routed multi-provider search and evidence registration.

Provider adapters never receive a raw network client in production. Wrap the
trusted transport so every API request is checked for domain allow-list,
robots permission, operator terms approval, rate limits, pinned public transport,
and exact response URL before parsing.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from .acquisition import (
    DocumentFetcher,
    DomainRateLimiter,
    ResearchPermissionChecker,
    SearchProvider,
    SearchRequest,
    SearchResult,
    _validate_public_transport,
)
from .research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
    ResearchSource,
    ResearchSourceRegistry,
    canonicalize_source_url,
)


class SearchCatalogError(RuntimeError):
    pass


class PolicyEnforcedSearchFetcher:
    """DocumentFetcher decorator that applies research policy to API requests."""

    def __init__(
        self,
        *,
        policy: ResearchPolicy,
        permission_checker: ResearchPermissionChecker,
        rate_limiter: DomainRateLimiter,
        transport: DocumentFetcher,
    ) -> None:
        self.policy = policy
        self.permission_checker = permission_checker
        self.rate_limiter = rate_limiter
        self.transport = transport

    async def fetch(self, url: str, *, max_bytes: int, timeout_seconds: float):
        canonical = canonicalize_source_url(url)
        robots, terms = await self.permission_checker.check(canonical)
        authorized = self.policy.authorize_url(
            canonical, robots=robots, terms=terms
        )
        domain = (urlsplit(authorized).hostname or "").lower()
        await self.rate_limiter.acquire(domain)
        response = await self.transport.fetch(
            authorized, max_bytes=max_bytes, timeout_seconds=timeout_seconds
        )
        _validate_public_transport(response)
        if canonicalize_source_url(response.url) != authorized:
            raise ResearchPolicyDenied(
                "Search transport returned a response for an unexpected URL"
            )
        if len(response.body) > max_bytes:
            raise ResearchPolicyDenied("Search API response exceeded its request byte limit")
        self.policy.validate_document_size(len(response.body))
        return response


@dataclass(frozen=True)
class CatalogSearchEntry:
    citation_id: str
    provider: str
    url: str
    title: str
    snippet: str
    publisher: str
    published_at: str | None


@dataclass(frozen=True)
class CatalogSearchResponse:
    results: tuple[CatalogSearchEntry, ...]
    provider_errors: dict[str, str]


class SearchCatalog:
    """Runs selected trusted providers and registers policy-approved citations."""

    def __init__(
        self,
        *,
        providers: dict[str, SearchProvider],
        policy: ResearchPolicy,
        permission_checker: ResearchPermissionChecker,
        registry: ResearchSourceRegistry | None = None,
    ) -> None:
        if not providers:
            raise ValueError("At least one trusted search provider is required")
        if any(not name.replace("_", "").isalnum() for name in providers):
            raise ValueError("Provider names must be simple identifiers")
        self.providers = dict(providers)
        self.policy = policy
        self.permission_checker = permission_checker
        self.registry = registry or ResearchSourceRegistry()

    async def search(
        self,
        query: str,
        *,
        provider_names: tuple[str, ...] | None = None,
        max_results: int = 10,
        task_id: str | None = None,
        parent_task_id: str | None = None,
    ) -> CatalogSearchResponse:
        request = SearchRequest(query=query, max_results=max_results)
        selected = provider_names or tuple(self.providers)
        if not selected:
            raise ValueError("Select one or more configured providers")
        if len(set(selected)) != len(selected):
            raise ValueError("Duplicate provider names are not allowed")
        if len(selected) > len(self.providers):
            raise ValueError("Select no more than the configured provider count")
        unknown = set(selected) - self.providers.keys()
        if unknown:
            raise ValueError("Unknown search provider requested")

        results: list[CatalogSearchEntry] = []
        errors: dict[str, str] = {}
        seen_urls: set[str] = set()
        for name in selected:
            try:
                found = await self.providers[name].search(request)
                for item in found[:max_results]:
                    try:
                        canonical = canonicalize_source_url(item.url)
                        robots, terms = await self.permission_checker.check(canonical)
                        self.policy.authorize_url(
                            canonical, robots=robots, terms=terms
                        )
                        host = (urlsplit(canonical).hostname or "").lower()
                        if canonical in seen_urls:
                            continue
                        source = self.registry.add(
                            ResearchSource(
                                url=canonical,
                                title=item.title[:500],
                                publisher=item.publisher[:300],
                                published_at=item.published_at[:100] if isinstance(item.published_at, str) else None,
                                content=item.snippet[:4000],
                                content_type="text/plain",
                                robots_status=robots,
                                terms_status=terms,
                                metadata={
                                    "source_type": "search_result",
                                    "provider": name,
                                    "host": host,
                                },
                            ),
                            self.policy,
                        )
                    except (ResearchPolicyDenied, ValueError):
                        continue
                    if task_id is not None:
                        self.registry.associate_task(task_id, source.citation_id)
                    if parent_task_id is not None:
                        self.registry.associate_task(parent_task_id, source.citation_id)
                    seen_urls.add(canonical)
                    results.append(
                        CatalogSearchEntry(
                            citation_id=source.citation_id,
                            provider=name,
                            url=source.url,
                            title=source.title,
                            snippet=item.snippet[:4000],
                            publisher=source.publisher,
                            published_at=source.published_at,
                        )
                    )
                    if len(results) >= max_results:
                        break
            except Exception as exc:
                # Do not return exception text from a provider to an agent.
                errors[name] = type(exc).__name__
            if len(results) >= max_results:
                break

        if not results and len(errors) == len(selected):
            raise SearchCatalogError("All selected search providers failed")
        return CatalogSearchResponse(tuple(results), errors)
