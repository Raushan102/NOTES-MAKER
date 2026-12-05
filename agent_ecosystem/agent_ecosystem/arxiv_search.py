"""arXiv Atom API search provider.

Uses the public arXiv export API through the trusted single-hop fetcher. It
normalizes scholarly records into the ecosystem's provider-neutral SearchResult
contract; it does not download PDFs or grant workers direct network access.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urlsplit, urlunsplit

from .acquisition import DocumentFetcher, SearchRequest, SearchResult
from .research import ResearchPolicyDenied, canonicalize_source_url


ATOM_NS = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


class ArxivSearchError(RuntimeError):
    pass


class ArxivSearchProvider:
    """Search arXiv via its Atom API; the endpoint and fetcher are injectable."""

    def __init__(
        self,
        *,
        fetcher: DocumentFetcher,
        api_url: str = "https://export.arxiv.org/api/query",
        timeout_seconds: float = 20.0,
        max_response_bytes: int = 2_000_000,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        canonical = canonicalize_source_url(api_url)
        parsed = urlsplit(canonical)
        if parsed.path.rstrip("/") != "/api/query":
            raise ValueError("arXiv API URL must end in /api/query")
        if parsed.hostname not in {"export.arxiv.org", "arxiv.org"}:
            raise ValueError("arXiv API host must be export.arxiv.org or arxiv.org")
        self.fetcher = fetcher
        self.api_url = canonical
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        parsed = urlsplit(self.api_url)
        # Search all indexed fields. urlencode safely encodes user-controlled
        # search syntax; the API query itself is data, not a URL fragment.
        query = {
            "search_query": f"all:{request.query.strip()}",
            "start": "0",
            "max_results": str(min(request.max_results, 50)),
            "sortBy": "relevance",
            "sortOrder": "descending",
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
            raise ArxivSearchError("arXiv search request failed") from exc

        if response.url != url:
            raise ArxivSearchError("Search transport returned an unexpected URL")
        if response.status_code != 200:
            raise ArxivSearchError(
                f"arXiv search returned HTTP status {response.status_code}"
            )
        content_type = response.content_type.split(";", 1)[0].strip().lower()
        if content_type not in {"application/atom+xml", "application/xml", "text/xml"}:
            raise ArxivSearchError("arXiv search returned an unexpected content type")
        if len(response.body) > self.max_response_bytes:
            raise ArxivSearchError("arXiv search response exceeded its size limit")
        # Reject DTD/entity declarations. ElementTree does not resolve external
        # entities, but refusing declarations narrows parser attack surface.
        upper_body = response.body.upper()
        if b"<!DOCTYPE" in upper_body or b"<!ENTITY" in upper_body:
            raise ArxivSearchError("arXiv response contains a forbidden XML declaration")
        try:
            root = ET.fromstring(response.body)
        except ET.ParseError as exc:
            raise ArxivSearchError("arXiv search returned malformed Atom XML") from exc

        results: list[SearchResult] = []
        for entry in root.findall(f"{ATOM_NS}entry"):
            title_node = entry.find(f"{ATOM_NS}title")
            summary_node = entry.find(f"{ATOM_NS}summary")
            # Atom text constructs may contain nested XHTML; findtext() only
            # returns the leading .text segment and silently truncates it.
            title = " ".join("".join(title_node.itertext()).split()) if title_node is not None else ""
            summary = " ".join("".join(summary_node.itertext()).split()) if summary_node is not None else ""
            if not title:
                continue
            published = entry.findtext(f"{ATOM_NS}published")
            identifier = (entry.findtext(f"{ATOM_NS}id") or "").strip()
            pdf_link = None
            for link in entry.findall(f"{ATOM_NS}link"):
                if link.attrib.get("title", "").lower() == "pdf":
                    pdf_link = link.attrib.get("href")
                    break
            candidate = identifier or pdf_link
            if not candidate:
                continue
            try:
                paper_url = canonicalize_source_url(candidate)
            except ResearchPolicyDenied:
                continue
            paper_host = (urlsplit(paper_url).hostname or "").lower()
            if paper_host not in {"arxiv.org", "export.arxiv.org"}:
                continue
            if request.domains and not any(
                paper_host == domain.lower().lstrip(".")
                or paper_host.endswith("." + domain.lower().lstrip("."))
                for domain in request.domains
            ):
                continue
            authors = [
                " ".join((author.findtext(f"{ATOM_NS}name") or "").split())
                for author in entry.findall(f"{ATOM_NS}author")
            ]
            results.append(
                SearchResult(
                    url=paper_url,
                    title=title[:500],
                    snippet=summary[:4000],
                    publisher="arXiv",
                    published_at=published,
                )
            )
            if len(results) >= request.max_results:
                break
        return tuple(results)
