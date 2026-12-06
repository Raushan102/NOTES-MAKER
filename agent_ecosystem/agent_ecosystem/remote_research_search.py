"""Authenticated research-search gateway API and private service client."""
from __future__ import annotations

import hmac
import json
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .search_catalog import SearchCatalog, SearchCatalogError
from .research import canonicalize_source_url


class ResearchSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=2, max_length=1000)
    task_id: str = Field(min_length=1, max_length=64)
    parent_task_id: str | None = Field(default=None, min_length=1, max_length=64)
    providers: list[str] = Field(default_factory=list, max_length=5)
    max_results: int = Field(default=8, ge=1, le=20)

    @field_validator("providers")
    @classmethod
    def validate_providers(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Provider names must be unique")
        for name in value:
            if not name.replace("_", "").isalnum() or len(name) > 40:
                raise ValueError("Provider name is invalid")
        return value


class ResearchSearchResult(BaseModel):
    citation_id: str
    provider: str
    url: str
    title: str
    snippet: str
    publisher: str
    published_at: str | None = None


class ResearchSearchResponse(BaseModel):
    results: list[ResearchSearchResult]
    provider_errors: dict[str, str]


class ResearchEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=64)
    citation_ids: list[str] = Field(min_length=1, max_length=3)

    @field_validator("citation_ids")
    @classmethod
    def validate_citation_ids(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Citation IDs must be unique")
        if any(len(item) != 16 or any(ch not in "0123456789abcdef" for ch in item.lower()) for item in value):
            raise ValueError("Citation ID is invalid")
        return value


class ResearchEvidenceItem(BaseModel):
    citation_id: str
    url: str
    title: str
    publisher: str
    published_at: str | None
    content: str
    content_sha256: str
    robots_status: str
    terms_status: str
    metadata: dict[str, str]


class ResearchEvidenceResponse(BaseModel):
    results: list[ResearchEvidenceItem]


def create_research_search_router(
    catalog: SearchCatalog, *, service_token: str
) -> APIRouter:
    if len(service_token) < 32:
        raise ValueError("Research search token must contain at least 32 characters")
    router = APIRouter()

    @router.post("/internal/research-search", response_model=ResearchSearchResponse)
    async def search(
        payload: ResearchSearchRequest,
        x_research_gateway_token: str | None = Header(default=None),
    ):
        if not x_research_gateway_token or not hmac.compare_digest(
            x_research_gateway_token.encode(), service_token.encode()
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            response = await catalog.search(
                payload.query,
                provider_names=tuple(payload.providers) if payload.providers else None,
                max_results=payload.max_results,
                task_id=payload.task_id,
                parent_task_id=payload.parent_task_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid provider selection") from exc
        except SearchCatalogError as exc:
            raise HTTPException(status_code=502, detail="Research providers unavailable") from exc
        return ResearchSearchResponse(
            results=[
                ResearchSearchResult(
                    citation_id=item.citation_id,
                    provider=item.provider,
                    url=item.url,
                    title=item.title,
                    snippet=item.snippet,
                    publisher=item.publisher,
                    published_at=item.published_at,
                )
                for item in response.results
            ],
            provider_errors=response.provider_errors,
        )

    @router.post("/internal/research-evidence", response_model=ResearchEvidenceResponse)
    async def get_evidence(
        payload: ResearchEvidenceRequest,
        x_research_gateway_token: str | None = Header(default=None),
    ):
        if not x_research_gateway_token or not hmac.compare_digest(
            x_research_gateway_token.encode(), service_token.encode()
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        registry = getattr(catalog, "registry", None)
        if registry is None or not hasattr(registry, "get_for_task"):
            raise HTTPException(status_code=503, detail="Evidence retrieval unavailable")
        results = []
        for citation_id in payload.citation_ids:
            try:
                source = registry.get_for_task(payload.task_id, citation_id)
            except KeyError:
                # Do not reveal whether a citation exists for another task.
                raise HTTPException(status_code=404, detail="Evidence not found for this task")
            results.append(ResearchEvidenceItem(
                citation_id=source.citation_id,
                url=source.url,
                title=source.title,
                publisher=source.publisher,
                published_at=source.published_at,
                content=source.content[:2500],
                content_sha256=source.content_sha256,
                robots_status=source.robots_status.value,
                terms_status=source.terms_status.value,
                metadata={str(k)[:60]: str(v)[:120] for k, v in list(source.metadata.items())[:6]},
            ))
        return ResearchEvidenceResponse(results=results)

    return router


class RemoteResearchSearchClient:
    """Agent-service client; it can only query the configured private gateway."""

    def __init__(
        self,
        base_url: str,
        *,
        service_token: str,
        timeout_seconds: float = 30.0,
        max_response_bytes: int = 128_000,
        client: Any = None,
    ) -> None:
        parsed = urlsplit(base_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local_http:
            raise ValueError("Research gateway URL must use HTTPS except loopback development")
        if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Research gateway URL must be a plain origin/path")
        if len(service_token) < 32:
            raise ValueError("Research gateway token must contain at least 32 characters")
        if timeout_seconds <= 0 or max_response_bytes < 1024:
            raise ValueError("Research search client limits are invalid")
        self.url = base_url.rstrip("/") + "/internal/research-search"
        self.evidence_url = base_url.rstrip("/") + "/internal/research-evidence"
        self.service_token = service_token
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._client = client
        self._owns_client = client is None

    async def _post_bounded_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Stream a gateway response and enforce the byte cap before buffering it."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds, follow_redirects=False, trust_env=False
            )
        chunks: list[bytes] = []
        total = 0
        async with self._client.stream(
            "POST",
            url,
            headers={"X-Research-Gateway-Token": self.service_token},
            json=payload,
            follow_redirects=False,
        ) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > self.max_response_bytes:
                    raise ValueError("Research gateway response exceeds its configured limit")
                chunks.append(chunk)
        try:
            decoded = json.loads(b"".join(chunks))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Research gateway returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise ValueError("Research gateway returned an invalid response object")
        return decoded

    async def search(
        self, query: str, *, task_id: str, parent_task_id: str | None = None, providers: tuple[str, ...] = (), max_results: int = 8
    ) -> dict[str, Any]:
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 1000:
            raise ValueError("Search query must contain 2 to 1000 characters")
        if not isinstance(task_id, str) or not task_id or len(task_id) > 64:
            raise ValueError("Task ID is invalid")
        if parent_task_id is not None and (not isinstance(parent_task_id, str) or not parent_task_id or len(parent_task_id) > 64):
            raise ValueError("Parent task ID is invalid")
        if not 1 <= max_results <= 20:
            raise ValueError("max_results must be between 1 and 20")
        if len(providers) > 5 or len(set(providers)) != len(providers):
            raise ValueError("Provider selection is invalid")
        payload = await self._post_bounded_json(
            self.url,
            {"query": query.strip(), "task_id": task_id, "parent_task_id": parent_task_id, "providers": list(providers), "max_results": max_results},
        )
        if set(payload) != {"results", "provider_errors"}:
            raise ValueError("Research gateway returned an invalid response")
        if not isinstance(payload["results"], list) or not isinstance(payload["provider_errors"], dict):
            raise ValueError("Research gateway returned invalid result collections")
        if len(payload["results"]) > max_results:
            raise ValueError("Research gateway exceeded the requested result count")
        normalized = []
        for item in payload["results"]:
            if not isinstance(item, dict) or set(item) != {
                "citation_id", "provider", "url", "title", "snippet", "publisher", "published_at"
            }:
                raise ValueError("Research gateway returned a malformed search result")
            for key in ("citation_id", "provider", "url", "title", "snippet", "publisher"):
                if not isinstance(item[key], str):
                    raise ValueError("Research gateway returned invalid result fields")
            if len(item["citation_id"]) != 16 or any(ch not in "0123456789abcdef" for ch in item["citation_id"]):
                raise ValueError("Research gateway returned an invalid citation ID")
            try:
                safe_url = canonicalize_source_url(item["url"])
            except Exception as exc:
                raise ValueError("Research gateway returned an unsafe source URL") from exc
            normalized.append({
                "citation_id": item["citation_id"],
                "provider": item["provider"][:40],
                "url": safe_url[:2048],
                "title": item["title"][:500],
                "snippet": item["snippet"][:4000],
                "publisher": item["publisher"][:300],
                "published_at": item["published_at"][:100] if isinstance(item["published_at"], str) else None,
            })
        errors = {
            str(key)[:40]: str(value)[:80]
            for key, value in payload["provider_errors"].items()
            if isinstance(key, str) and isinstance(value, str)
        }
        return {"results": normalized, "provider_errors": errors}

    async def fetch_evidence(
        self, task_id: str, citation_ids: tuple[str, ...]
    ) -> dict[str, Any]:
        if not task_id or len(task_id) > 64:
            raise ValueError("Task ID is invalid")
        if not 1 <= len(citation_ids) <= 3 or len(set(citation_ids)) != len(citation_ids):
            raise ValueError("Select between one and three unique citation IDs")
        if any(not isinstance(item, str) or len(item) != 16 or any(ch not in "0123456789abcdef" for ch in item.lower()) for item in citation_ids):
            raise ValueError("Citation ID is invalid")
        payload = await self._post_bounded_json(
            self.evidence_url,
            {"task_id": task_id, "citation_ids": list(citation_ids)},
        )
        if set(payload) != {"results"} or not isinstance(payload["results"], list):
            raise ValueError("Research gateway returned malformed evidence")
        if len(payload["results"]) != len(citation_ids):
            raise ValueError("Research gateway returned an incomplete evidence set")
        normalized = []
        returned_ids: set[str] = set()
        for item in payload["results"]:
            required = {
                "citation_id", "url", "title", "publisher", "published_at",
                "content", "content_sha256", "robots_status", "terms_status", "metadata",
            }
            if not isinstance(item, dict) or set(item) != required:
                raise ValueError("Research gateway returned malformed evidence")
            if not all(isinstance(item[key], str) for key in (
                "citation_id", "url", "title", "publisher", "content",
                "content_sha256", "robots_status", "terms_status",
            )):
                raise ValueError("Research gateway returned invalid evidence fields")
            if item["citation_id"] not in citation_ids or item["citation_id"] in returned_ids:
                raise ValueError("Research gateway returned evidence outside the requested set")
            returned_ids.add(item["citation_id"])
            safe_url = canonicalize_source_url(item["url"])
            if len(item["content"]) > 2500 or not isinstance(item["metadata"], dict):
                raise ValueError("Research gateway exceeded evidence field limits")
            normalized.append({**item, "url": safe_url[:1000], "title": item["title"][:250], "publisher": item["publisher"][:150], "metadata": {
                str(k)[:60]: str(v)[:120] for k, v in list(item["metadata"].items())[:6]
            }})
        if returned_ids != set(citation_ids):
            raise ValueError("Research gateway returned an incomplete evidence set")
        return {"results": normalized}

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
