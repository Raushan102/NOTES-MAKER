"""Public MediaWiki search adapter.

This adapter calls a configurable MediaWiki Action API endpoint through the
trusted single-hop DocumentFetcher. It is a search provider, not an agent tool:
workers receive only normalized SearchResult records.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit, urlunsplit, quote

from .acquisition import DocumentFetcher, SearchRequest, SearchResult
from .research import ResearchPolicyDenied, canonicalize_source_url


class SearchProviderError(RuntimeError):
    pass


class _SnippetText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        if value:
            self.parts.append(value)


def _plain_snippet(markup: str) -> str:
    parser = _SnippetText()
    parser.feed(markup)
    parser.close()
    return " ".join(parser.parts)


class MediaWikiSearchProvider:
    """Search a MediaWiki Action API endpoint using a trusted HTTP transport.

    The endpoint is configuration, allowing Wikimedia projects or a self-hosted
    MediaWiki instance. Only HTTP(S) URLs are accepted; transport policy still
    performs DNS/IP validation and pins the actual connection.
    """

    def __init__(
        self,
        *,
        fetcher: DocumentFetcher,
        api_url: str = "https://en.wikipedia.org/w/api.php",
        timeout_seconds: float = 15.0,
        max_response_bytes: int = 1_000_000,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        canonical = canonicalize_source_url(api_url)
        parsed = urlsplit(canonical)
        if parsed.path.rstrip("/") != "/w/api.php":
            raise ValueError("MediaWiki API URL must end in /w/api.php")
        self.fetcher = fetcher
        self.api_url = canonical
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        parsed = urlsplit(self.api_url)
        query = {
            "action": "query",
            "list": "search",
            "srsearch": request.query,
            "srnamespace": "0",
            "srlimit": str(min(request.max_results, 50)),
            "format": "json",
            "formatversion": "2",
            "utf8": "1",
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
            raise SearchProviderError("MediaWiki search request failed") from exc

        if response.url != url:
            raise SearchProviderError("Search transport returned an unexpected URL")
        if response.status_code != 200:
            raise SearchProviderError(
                f"MediaWiki search returned HTTP status {response.status_code}"
            )
        if response.content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise SearchProviderError("MediaWiki search returned a non-JSON response")
        if len(response.body) > self.max_response_bytes:
            raise SearchProviderError("MediaWiki search response exceeded its size limit")

        try:
            payload = json.loads(response.body.decode("utf-8"))
            items = payload["query"]["search"]
            if not isinstance(items, list):
                raise TypeError("search result is not a list")
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise SearchProviderError("MediaWiki search returned invalid JSON data") from exc

        results: list[SearchResult] = []
        api_host = parsed.hostname or ""
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("title"), str):
                continue
            title = item["title"].strip()
            if not title:
                continue
            safe_title = quote(title.replace(" ", "_"), safe="()-._~")
            page_url = f"{parsed.scheme}://{parsed.netloc}/wiki/{safe_title}"
            try:
                page_url = canonicalize_source_url(page_url)
            except ResearchPolicyDenied:
                continue
            result_host = (urlsplit(page_url).hostname or "").lower()
            if request.domains and not any(
                result_host == domain.lower().lstrip(".")
                or result_host.endswith("." + domain.lower().lstrip("."))
                for domain in request.domains
            ):
                continue
            results.append(
                SearchResult(
                    url=page_url,
                    title=title[:500],
                    snippet=_plain_snippet(str(item.get("snippet", "")))[:4000],
                    publisher=api_host,
                )
            )
            if len(results) >= request.max_results:
                break
        return tuple(results)
