"""Policy-aware research evidence contracts; fetching is delegated to adapters.

This module stores provenance and validates destinations before an adapter is
allowed to fetch. It does not itself crawl the network or bypass site policies.
"""
from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from urllib.parse import urlsplit, urlunsplit


class ResearchPolicyDenied(PermissionError):
    pass


class PermissionStatus(StrEnum):
    UNKNOWN = "unknown"
    ALLOWED = "allowed"
    DISALLOWED = "disallowed"


@dataclass(frozen=True)
class ResearchPolicy:
    allowed_domains: frozenset[str] = frozenset()
    blocked_domains: frozenset[str] = frozenset()
    max_document_bytes: int = 5_000_000
    require_robots_check: bool = True
    require_terms_review: bool = True

    def __post_init__(self) -> None:
        if self.max_document_bytes < 1:
            raise ValueError("max_document_bytes must be positive")

    def authorize_url(
        self,
        url: str,
        *,
        robots: PermissionStatus = PermissionStatus.UNKNOWN,
        terms: PermissionStatus = PermissionStatus.UNKNOWN,
    ) -> str:
        canonical = canonicalize_source_url(url)
        host = (urlsplit(canonical).hostname or "").lower().rstrip(".")
        if host in self.blocked_domains or any(host.endswith("." + d) for d in self.blocked_domains):
            raise ResearchPolicyDenied("The destination domain is blocked by research policy")
        if self.allowed_domains and not (
            host in self.allowed_domains
            or any(host.endswith("." + d) for d in self.allowed_domains)
        ):
            raise ResearchPolicyDenied("The destination domain is not allow-listed")
        if self.require_robots_check and robots != PermissionStatus.ALLOWED:
            raise ResearchPolicyDenied("Robots permission must be checked and allowed before fetching")
        if self.require_terms_review and terms != PermissionStatus.ALLOWED:
            raise ResearchPolicyDenied("Site terms must be reviewed and approved before fetching")
        return canonical

    def validate_document_size(self, byte_count: int) -> None:
        if byte_count < 0 or byte_count > self.max_document_bytes:
            raise ResearchPolicyDenied("Fetched document exceeds the configured size limit")


def canonicalize_source_url(url: str) -> str:
    """Normalize a public HTTP(S) URL and reject obvious local/credential targets.

    Network adapters must additionally validate every resolved IP address at
    connection time to prevent DNS rebinding and private-network SSRF.
    """
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ResearchPolicyDenied("Only HTTP and HTTPS research URLs are allowed")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ResearchPolicyDenied("URL must contain a public host and no embedded credentials")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost") or host.endswith(".local"):
        raise ResearchPolicyDenied("Local hostnames are not valid research destinations")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private or address.is_loopback or address.is_link_local
        or address.is_multicast or address.is_reserved or address.is_unspecified
    ):
        raise ResearchPolicyDenied("Private or special-use IP addresses are not valid research destinations")
    port = parsed.port
    permitted_port = 443 if parsed.scheme.lower() == "https" else 80
    if port is not None and port != permitted_port:
        raise ResearchPolicyDenied("Non-standard research destination ports are not allowed")
    netloc = host if port is None or port == permitted_port else f"{host}:{port}"
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme.lower(), netloc, path, parsed.query, ""))


@dataclass(frozen=True)
class ResearchSource:
    url: str
    title: str
    publisher: str = ""
    author: str = ""
    published_at: str | None = None
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    content: str = ""
    content_type: str = "text/plain"
    license_note: str | None = None
    robots_status: PermissionStatus = PermissionStatus.UNKNOWN
    terms_status: PermissionStatus = PermissionStatus.UNKNOWN
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def content_sha256(self) -> str:
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    @property
    def citation_id(self) -> str:
        return hashlib.sha256(self.url.encode("utf-8")).hexdigest()[:16]


class ResearchSourceRegistry:
    """In-memory evidence registry with stable IDs and duplicate detection."""

    MAX_TASK_EVIDENCE_LINKS = 500

    def __init__(self) -> None:
        self._sources: dict[str, ResearchSource] = {}
        self._content_index: dict[str, str] = {}
        self._task_sources: dict[str, set[str]] = {}

    def add(self, source: ResearchSource, policy: ResearchPolicy) -> ResearchSource:
        canonical = policy.authorize_url(
            source.url, robots=source.robots_status, terms=source.terms_status
        )
        policy.validate_document_size(len(source.content.encode("utf-8")))
        normalized = ResearchSource(
            url=canonical,
            title=source.title,
            publisher=source.publisher,
            author=source.author,
            published_at=source.published_at,
            retrieved_at=source.retrieved_at,
            content=source.content,
            content_type=source.content_type,
            license_note=source.license_note,
            robots_status=source.robots_status,
            terms_status=source.terms_status,
            metadata=dict(source.metadata),
        )
        existing = self._sources.get(normalized.citation_id)
        if existing is not None:
            return existing
        self._sources[normalized.citation_id] = normalized
        self._content_index.setdefault(normalized.content_sha256, normalized.citation_id)
        return normalized

    def get(self, citation_id: str) -> ResearchSource:
        return self._sources[citation_id]

    def associate_task(self, task_id: str, citation_id: str) -> None:
        if not task_id or len(task_id) > 64:
            raise ValueError("Task ID is invalid")
        if citation_id not in self._sources:
            raise KeyError(citation_id)
        linked = self._task_sources.setdefault(task_id, set())
        if citation_id not in linked and len(linked) >= self.MAX_TASK_EVIDENCE_LINKS:
            raise ValueError("Task evidence link limit has been reached")
        linked.add(citation_id)

    def get_for_task(self, task_id: str, citation_id: str) -> ResearchSource:
        if citation_id not in self._task_sources.get(task_id, set()):
            raise KeyError(citation_id)
        return self.get(citation_id)

    def list_for_task(self, task_id: str) -> tuple[ResearchSource, ...]:
        ids = self._task_sources.get(task_id, set())
        return tuple(self._sources[item] for item in sorted(ids))

    def find_duplicate_content(self, content: str) -> ResearchSource | None:
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        citation_id = self._content_index.get(digest)
        return self._sources.get(citation_id) if citation_id else None

    def list_sources(self) -> tuple[ResearchSource, ...]:
        return tuple(self._sources.values())
