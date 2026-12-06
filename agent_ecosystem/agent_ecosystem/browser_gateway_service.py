"""Deployable private gateway bootstrap with robots and operator terms controls.

Only exact configured research domains (and their subdomains) are eligible.
Robots is fetched over the DNS-pinned transport; terms approval is an explicit
operator-maintained allow-list, never inferred by an agent.
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from fastapi import FastAPI

from .acquisition import FetchedDocument, ResearchAcquisitionService
from .browser_rendering import BrowserNetworkGateway, BrowserRenderLimits
from .http_transport import AiohttpPinnedFetcher
from .research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
    canonicalize_source_url,
)
from .remote_browser_gateway import create_browser_gateway_app
from .remote_research_search import create_research_search_router
from .search_catalog import PolicyEnforcedSearchFetcher, SearchCatalog
from .mediawiki_search import MediaWikiSearchProvider
from .commons_image_search import CommonsImageSearchProvider
from .arxiv_search import ArxivSearchProvider
from .crossref_search import CrossrefSearchProvider
from .sqlite_evidence import SQLiteResearchSourceRegistry


USER_AGENT = "NOTES-MAKER-AgentEcosystem"


def _domain_matches(host: str, configured: frozenset[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == item or host.endswith("." + item) for item in configured)


class RobotsAndTermsChecker:
    def __init__(self, fetcher, *, approved_terms_domains: frozenset[str]):
        self.fetcher = fetcher
        self.approved_terms_domains = approved_terms_domains
        self._robots_cache: dict[str, tuple[float, RobotFileParser | None, bool]] = {}
        self._lock = asyncio.Lock()

    async def _robots(self, url: str) -> bool:
        parsed = urlsplit(url)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "/", "", ""))
        async with self._lock:
            cached = self._robots_cache.get(origin)
            if cached and cached[0] > time.monotonic():
                parser, allowed = cached[1], cached[2]
                if parser is None:
                    return allowed
                return parser.can_fetch(USER_AGENT, url)

        robots_url = urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
        try:
            response: FetchedDocument = await self.fetcher.fetch(
                robots_url, max_bytes=512_000, timeout_seconds=10
            )
        except Exception:
            # A robots network/server failure is fail-closed.
            async with self._lock:
                self._robots_cache[origin] = (time.monotonic() + 60, None, False)
            return False

        if 400 <= response.status_code < 500 and response.status_code != 429:
            # RFC 9309 treats an unavailable robots file (4xx) as no restrictions.
            parser = None
            allowed = True
        elif response.status_code == 200:
            parser = RobotFileParser()
            parser.set_url(robots_url)
            try:
                parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
                allowed = parser.can_fetch(USER_AGENT, url)
            except Exception:
                parser, allowed = None, False
        else:
            parser, allowed = None, False

        async with self._lock:
            self._robots_cache[origin] = (time.monotonic() + 300, parser, allowed)
        if parser is None:
            return allowed
        return parser.can_fetch(USER_AGENT, url)

    async def check(self, url: str) -> tuple[PermissionStatus, PermissionStatus]:
        canonical = canonicalize_source_url(url)
        host = (urlsplit(canonical).hostname or "").lower()
        robots = (
            PermissionStatus.ALLOWED
            if await self._robots(canonical)
            else PermissionStatus.DISALLOWED
        )
        terms = (
            PermissionStatus.ALLOWED
            if _domain_matches(host, self.approved_terms_domains)
            else PermissionStatus.DISALLOWED
        )
        return robots, terms


class PerDomainRateLimiter:
    def __init__(self, minimum_interval_seconds: float = 1.0):
        if minimum_interval_seconds < 0:
            raise ValueError("minimum interval cannot be negative")
        self.minimum_interval_seconds = minimum_interval_seconds
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def acquire(self, domain: str) -> None:
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            wait = self.minimum_interval_seconds - (now - self._last_request.get(domain, 0))
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request[domain] = time.monotonic()


@dataclass(frozen=True)
class BrowserGatewaySettings:
    service_token: str
    allowed_domains: frozenset[str]
    terms_approved_domains: frozenset[str]
    blocked_domains: frozenset[str] = frozenset()
    max_requests: int = 80
    max_total_bytes: int = 12_000_000
    max_resource_bytes: int = 3_000_000
    minimum_interval_seconds: float = 1.0
    search_max_results: int = 8
    search_timeout_seconds: float = 20.0
    evidence_db_path: str = "/var/lib/agent-ecosystem/evidence.sqlite3"
    evidence_max_sources: int = 100_000
    evidence_max_content_bytes: int = 5_000_000

    def __post_init__(self):
        if len(self.service_token) < 32:
            raise ValueError("Browser gateway token must contain at least 32 characters")
        if not self.allowed_domains:
            raise ValueError("At least one explicit research domain must be configured")
        if not self.terms_approved_domains.issubset(self.allowed_domains):
            raise ValueError("Terms-approved domains must be within the research allow-list")
        if self.max_requests < 1 or self.max_total_bytes < 1 or self.max_resource_bytes < 1:
            raise ValueError("Gateway limits must be positive")
        if not 1 <= self.search_max_results <= 20 or self.search_timeout_seconds <= 0:
            raise ValueError("Research search limits are invalid")
        if not self.evidence_db_path or self.evidence_max_sources < 1 or self.evidence_max_content_bytes < 1:
            raise ValueError("Evidence storage configuration is invalid")

    @classmethod
    def from_env(cls):
        def domains(name):
            return frozenset(
                value.strip().lower().rstrip(".")
                for value in os.getenv(name, "").split(",")
                if value.strip()
            )
        return cls(
            service_token=os.getenv("BROWSER_GATEWAY_TOKEN", ""),
            allowed_domains=domains("RESEARCH_ALLOWED_DOMAINS"),
            terms_approved_domains=domains("RESEARCH_TERMS_APPROVED_DOMAINS"),
            blocked_domains=domains("RESEARCH_BLOCKED_DOMAINS"),
            max_requests=int(os.getenv("BROWSER_GATEWAY_MAX_REQUESTS", "80")),
            max_total_bytes=int(os.getenv("BROWSER_GATEWAY_MAX_TOTAL_BYTES", "12000000")),
            max_resource_bytes=int(os.getenv("BROWSER_GATEWAY_MAX_RESOURCE_BYTES", "3000000")),
            minimum_interval_seconds=float(os.getenv("RESEARCH_MIN_DOMAIN_INTERVAL", "1.0")),
            search_max_results=int(os.getenv("RESEARCH_SEARCH_MAX_RESULTS", "8")),
            search_timeout_seconds=float(os.getenv("RESEARCH_SEARCH_TIMEOUT_SECONDS", "20")),
            evidence_db_path=os.getenv("RESEARCH_EVIDENCE_DB_PATH", "/var/lib/agent-ecosystem/evidence.sqlite3"),
            evidence_max_sources=int(os.getenv("RESEARCH_EVIDENCE_MAX_SOURCES", "100000")),
            evidence_max_content_bytes=int(os.getenv("RESEARCH_EVIDENCE_MAX_CONTENT_BYTES", "5000000")),
        )


def create_browser_gateway_service(
    settings: BrowserGatewaySettings | None = None,
    *,
    fetcher=None,
) -> FastAPI:
    chosen = settings or BrowserGatewaySettings.from_env()
    transport = fetcher or AiohttpPinnedFetcher()
    policy = ResearchPolicy(
        allowed_domains=chosen.allowed_domains,
        blocked_domains=chosen.blocked_domains,
        max_document_bytes=chosen.max_resource_bytes,
        require_robots_check=True,
        require_terms_review=True,
    )
    acquisition = ResearchAcquisitionService(
        policy=policy,
        search_provider=None,
        permission_checker=RobotsAndTermsChecker(
            transport,
            approved_terms_domains=chosen.terms_approved_domains,
        ),
        rate_limiter=PerDomainRateLimiter(chosen.minimum_interval_seconds),
        fetcher=transport,
        extractors=(),
    )
    gateway = BrowserNetworkGateway(
        acquisition,
        limits=BrowserRenderLimits(
            max_requests=chosen.max_requests,
            max_total_bytes=chosen.max_total_bytes,
            max_resource_bytes=chosen.max_resource_bytes,
        ),
    )
    app = create_browser_gateway_app(gateway, service_token=chosen.service_token)

    # Search providers run only inside this egress-controlled gateway. They
    # receive a policy-enforcing fetcher, never a raw HTTP client.
    search_fetcher = PolicyEnforcedSearchFetcher(
        policy=policy,
        permission_checker=acquisition.permission_checker,
        rate_limiter=acquisition.rate_limiter,
        transport=transport,
    )
    providers = {
        "mediawiki": MediaWikiSearchProvider(
            fetcher=search_fetcher,
            timeout_seconds=chosen.search_timeout_seconds,
            max_response_bytes=min(chosen.max_resource_bytes, 1_000_000),
        ),
        "commons_images": CommonsImageSearchProvider(
            fetcher=search_fetcher,
            timeout_seconds=chosen.search_timeout_seconds,
            max_response_bytes=min(chosen.max_resource_bytes, 1_000_000),
        ),
        "arxiv": ArxivSearchProvider(
            fetcher=search_fetcher,
            timeout_seconds=chosen.search_timeout_seconds,
            max_response_bytes=min(chosen.max_resource_bytes, 2_000_000),
        ),
        "crossref": CrossrefSearchProvider(
            fetcher=search_fetcher,
            timeout_seconds=chosen.search_timeout_seconds,
            max_response_bytes=min(chosen.max_resource_bytes, 2_000_000),
        ),
    }
    evidence_registry = SQLiteResearchSourceRegistry(
        chosen.evidence_db_path,
        max_sources=chosen.evidence_max_sources,
        max_content_bytes=chosen.evidence_max_content_bytes,
    )
    catalog = SearchCatalog(
        providers=providers,
        policy=policy,
        permission_checker=acquisition.permission_checker,
        registry=evidence_registry,
    )
    app.include_router(
        create_research_search_router(catalog, service_token=chosen.service_token)
    )

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
