"""Crossref scholarly metadata search provider.

Uses the public Crossref Works API through the trusted single-hop fetcher.
Returned DOI links are references only; fetching publisher content remains
subject to the research acquisition policy.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

from .acquisition import DocumentFetcher, SearchRequest, SearchResult
from .research import ResearchPolicyDenied, canonicalize_source_url


_DOI = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Z0-9]+$", re.IGNORECASE)


class CrossrefSearchError(RuntimeError):
    pass


class CrossrefSearchProvider:
    """Search Crossref bibliographic metadata with bounded API requests."""

    def __init__(
        self,
        *,
        fetcher: DocumentFetcher,
        api_url: str = "https://api.crossref.org/works",
        timeout_seconds: float = 20.0,
        max_response_bytes: int = 2_000_000,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        canonical = canonicalize_source_url(api_url)
        parsed = urlsplit(canonical)
        if parsed.hostname != "api.crossref.org" or parsed.path.rstrip("/") != "/works":
            raise ValueError("Crossref API URL must be https://api.crossref.org/works")
        self.fetcher = fetcher
        self.api_url = canonical
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        parsed = urlsplit(self.api_url)
        query = {
            "query.bibliographic": request.query.strip(),
            "rows": str(min(request.max_results, 50)),
            "select": "DOI,title,author,publisher,published,published-print,published-online,URL",
        }
        url = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urlencode(query), "")
        )
        try:
            response = await self.fetcher.fetch(
                url,
                max_bytes=self.max_response_bytes,
                timeout_seconds=self.timeout_seconds,
            )
        except Exception as exc:
            raise CrossrefSearchError("Crossref search request failed") from exc

        if response.url != url:
            raise CrossrefSearchError("Search transport returned an unexpected URL")
        if response.status_code != 200:
            raise CrossrefSearchError(
                f"Crossref search returned HTTP status {response.status_code}"
            )
        content_type = response.content_type.split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise CrossrefSearchError("Crossref search returned a non-JSON response")
        if len(response.body) > self.max_response_bytes:
            raise CrossrefSearchError("Crossref response exceeded its size limit")
        try:
            payload = json.loads(response.body.decode("utf-8"))
            items = payload["message"]["items"]
            if not isinstance(items, list):
                raise TypeError("items is not a list")
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise CrossrefSearchError("Crossref returned invalid JSON data") from exc

        results: list[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            doi = item.get("DOI")
            if not isinstance(doi, str) or not _DOI.fullmatch(doi.strip()):
                continue
            doi = doi.strip()
            # Use a publisher URL only when the caller explicitly constrains
            # results to those domains; otherwise use the stable DOI resolver.
            landing_url = item.get("URL")
            candidate_url = (
                landing_url
                if request.domains and isinstance(landing_url, str) and landing_url.startswith("https://")
                else f"https://doi.org/{doi}"
            )
            try:
                doi_url = canonicalize_source_url(candidate_url)
            except ResearchPolicyDenied:
                continue
            result_host = (urlsplit(doi_url).hostname or "").lower()
            if request.domains and not any(
                result_host == domain.lower().lstrip(".")
                or result_host.endswith("." + domain.lower().lstrip("."))
                for domain in request.domains
            ):
                continue
            titles = item.get("title")
            title = titles[0].strip() if isinstance(titles, list) and titles and isinstance(titles[0], str) else ""
            if not title:
                title = doi
            published = None
            for key in ("published-online", "published-print", "published"):
                date_parts = (item.get(key) or {}).get("date-parts")
                if isinstance(date_parts, list) and date_parts and isinstance(date_parts[0], list):
                    parts = date_parts[0]
                    if parts and all(isinstance(part, int) for part in parts[:3]):
                        published = "-".join(f"{part:02d}" if index else str(part) for index, part in enumerate(parts[:3]))
                        break
            publisher = item.get("publisher")
            results.append(
                SearchResult(
                    url=doi_url,
                    title=title[:500],
                    snippet="",
                    publisher=publisher[:300] if isinstance(publisher, str) else "Crossref",
                    published_at=published,
                )
            )
            if len(results) >= request.max_results:
                break
        return tuple(results)
