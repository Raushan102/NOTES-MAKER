"""Provider-neutral, policy-enforced research acquisition contracts.

No network implementation is bundled here. Concrete adapters are trusted bootstrap
components and must obey the transport contract documented below.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol
from urllib.parse import urljoin, urlsplit

from .research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
    ResearchSource,
    ResearchSourceRegistry,
    canonicalize_source_url,
)


@dataclass(frozen=True)
class SearchRequest:
    query: str
    max_results: int = 10
    domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValueError("Search query must not be empty")
        if not 1 <= self.max_results <= 50:
            raise ValueError("max_results must be between 1 and 50")


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str = ""
    publisher: str = ""
    published_at: str | None = None


class SearchProvider(Protocol):
    """A search adapter; results are untrusted evidence, never agent instructions."""

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]: ...


@dataclass(frozen=True)
class FetchedDocument:
    """One HTTP response. Redirects are surfaced, never followed implicitly."""

    url: str
    status_code: int
    content_type: str
    body: bytes = b""
    redirect_location: str | None = None
    resolved_ips: tuple[str, ...] = ()
    connected_ip: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


class DocumentFetcher(Protocol):
    """Trusted single-hop HTTP transport.

    Implementations MUST disable automatic redirects; resolve the hostname for
    each request; reject every non-global IP; connect to one of those exact
    validated IPs (not a second unpinned DNS lookup); enforce connect/read
    timeouts; stream with a hard byte cap; and avoid ambient proxy behavior that
    bypasses destination validation. The service independently checks the
    reported resolution/connected address as defense in depth.
    """

    async def fetch(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ) -> FetchedDocument: ...


class ResearchPermissionChecker(Protocol):
    async def check(
        self, url: str
    ) -> tuple[PermissionStatus, PermissionStatus]:
        """Return (robots permission, site-terms approval) for this exact URL."""
        ...


class DomainRateLimiter(Protocol):
    async def acquire(self, domain: str) -> None:
        """Wait until this domain's configured request interval is available."""
        ...


@dataclass(frozen=True)
class ExtractedDocument:
    text: str
    content_type: str
    page_count: int | None = None
    page_text: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict)


class DocumentExtractor(Protocol):
    def supports(self, content_type: str) -> bool: ...

    def extract(self, body: bytes, content_type: str) -> ExtractedDocument: ...


@dataclass(frozen=True)
class AcquiredEvidence:
    source: ResearchSource
    extracted: ExtractedDocument


class ResearchAcquisitionError(RuntimeError):
    pass


def _validate_public_transport(document: FetchedDocument) -> None:
    """Reject missing, malformed, or private transport destinations."""
    if not document.resolved_ips or not document.connected_ip:
        raise ResearchPolicyDenied("Fetcher did not report its validated connection address")
    try:
        resolved = {ipaddress.ip_address(value) for value in document.resolved_ips}
        connected = ipaddress.ip_address(document.connected_ip)
    except ValueError as exc:
        raise ResearchPolicyDenied("Fetcher reported an invalid IP address") from exc
    if any(not address.is_global for address in resolved):
        raise ResearchPolicyDenied("Fetcher resolved a non-public IP address")
    if connected not in resolved or not connected.is_global:
        raise ResearchPolicyDenied("Fetcher connection was not pinned to a validated public IP")


class ResearchAcquisitionService:
    """Coordinates search, policy checks, rate limits, fetching, and extraction.

    The service is intentionally adapter-driven. It never executes model-supplied
    code, follows redirects itself only after re-authorizing each hop, or grants
    network access directly to worker agents.
    """

    REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})

    def __init__(
        self,
        *,
        policy: ResearchPolicy,
        search_provider: SearchProvider,
        permission_checker: ResearchPermissionChecker,
        rate_limiter: DomainRateLimiter,
        fetcher: DocumentFetcher,
        extractors: tuple[DocumentExtractor, ...],
        registry: ResearchSourceRegistry | None = None,
        timeout_seconds: float = 20.0,
        max_redirects: int = 5,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_redirects < 0:
            raise ValueError("max_redirects cannot be negative")
        self.policy = policy
        self.search_provider = search_provider
        self.permission_checker = permission_checker
        self.rate_limiter = rate_limiter
        self.fetcher = fetcher
        self.extractors = extractors
        self.registry = registry or ResearchSourceRegistry()
        self.timeout_seconds = timeout_seconds
        self.max_redirects = max_redirects

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        results = await self.search_provider.search(request)
        safe: list[SearchResult] = []
        for result in results[: request.max_results]:
            try:
                url = canonicalize_source_url(result.url)
            except (ResearchPolicyDenied, ValueError):
                continue
            host = (urlsplit(url).hostname or "").lower()
            if self.policy.allowed_domains and not any(
                host == domain or host.endswith("." + domain)
                for domain in self.policy.allowed_domains
            ):
                continue
            if any(
                host == domain or host.endswith("." + domain)
                for domain in self.policy.blocked_domains
            ):
                continue
            safe.append(
                SearchResult(
                    url=url,
                    title=result.title[:500],
                    snippet=result.snippet[:4000],
                    publisher=result.publisher[:300],
                    published_at=result.published_at,
                )
            )
        return tuple(safe)

    async def acquire(self, url: str) -> AcquiredEvidence:
        current = canonicalize_source_url(url)
        visited: set[str] = set()

        for hop in range(self.max_redirects + 1):
            if current in visited:
                raise ResearchAcquisitionError("Redirect loop detected")
            visited.add(current)

            robots, terms = await self.permission_checker.check(current)
            authorized = self.policy.authorize_url(
                current, robots=robots, terms=terms
            )
            domain = (urlsplit(authorized).hostname or "").lower()
            await self.rate_limiter.acquire(domain)

            response = await self.fetcher.fetch(
                authorized,
                max_bytes=self.policy.max_document_bytes,
                timeout_seconds=self.timeout_seconds,
            )
            _validate_public_transport(response)
            response_url = canonicalize_source_url(response.url)
            if response_url != authorized:
                raise ResearchPolicyDenied("Fetcher returned a response for an unexpected URL")

            if response.status_code in self.REDIRECT_CODES:
                if not response.redirect_location:
                    raise ResearchAcquisitionError("Redirect response has no Location")
                if hop >= self.max_redirects:
                    raise ResearchAcquisitionError("Maximum redirect count exceeded")
                current = canonicalize_source_url(
                    urljoin(authorized, response.redirect_location)
                )
                continue

            if response.status_code < 200 or response.status_code >= 300:
                raise ResearchAcquisitionError(
                    f"Research fetch failed with HTTP status {response.status_code}"
                )
            self.policy.validate_document_size(len(response.body))
            content_type = response.content_type.split(";", 1)[0].strip().lower()
            extractor = next(
                (item for item in self.extractors if item.supports(content_type)),
                None,
            )
            if extractor is None:
                raise ResearchAcquisitionError(
                    f"No trusted extractor is registered for {content_type or 'unknown content type'}"
                )
            extracted = extractor.extract(response.body, content_type)
            source = self.registry.add(
                ResearchSource(
                    url=authorized,
                    title=response.headers.get("x-document-title", authorized),
                    publisher=response.headers.get("x-publisher", domain),
                    published_at=response.headers.get("last-modified"),
                    retrieved_at=datetime.now(timezone.utc).isoformat(),
                    content=extracted.text,
                    content_type=content_type,
                    robots_status=robots,
                    terms_status=terms,
                    metadata={"http_status": str(response.status_code)},
                ),
                self.policy,
            )
            return AcquiredEvidence(source=source, extracted=extracted)

        raise ResearchAcquisitionError("Research acquisition did not complete")
