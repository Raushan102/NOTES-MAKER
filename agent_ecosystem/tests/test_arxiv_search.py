from urllib.parse import parse_qs, urlsplit

import pytest

from agent_ecosystem.acquisition import FetchedDocument, SearchRequest
from agent_ecosystem.arxiv_search import ArxivSearchError, ArxivSearchProvider


ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>https://arxiv.org/abs/2401.01234</id>
    <updated>2024-01-05T12:00:00Z</updated>
    <published>2024-01-04T10:00:00Z</published>
    <title>  A Study of Agent Systems  </title>
    <summary>We study <b>agent</b> systems and orchestration.</summary>
    <author><name>Example Author</name></author>
    <link href="https://arxiv.org/pdf/2401.01234" title="pdf" type="application/pdf"/>
  </entry>
</feed>
"""


class FakeFetcher:
    def __init__(self, body, *, status=200, content_type="application/atom+xml"):
        self.body = body
        self.status = status
        self.content_type = content_type
        self.calls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append((url, max_bytes, timeout_seconds))
        return FetchedDocument(
            url=url,
            status_code=self.status,
            content_type=self.content_type,
            body=self.body,
            resolved_ips=("151.101.3.42",),
            connected_ip="151.101.3.42",
        )


@pytest.mark.asyncio
async def test_arxiv_provider_parses_atom_and_returns_normalized_records():
    fetcher = FakeFetcher(ATOM.encode())
    provider = ArxivSearchProvider(fetcher=fetcher)

    results = await provider.search(SearchRequest("multi agent systems", max_results=7))

    assert len(results) == 1
    assert results[0].url == "https://arxiv.org/abs/2401.01234"
    assert results[0].title == "A Study of Agent Systems"
    assert results[0].snippet == "We study agent systems and orchestration."
    assert results[0].publisher == "arXiv"
    assert results[0].published_at == "2024-01-04T10:00:00Z"
    params = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert params["search_query"] == ["all:multi agent systems"]
    assert params["max_results"] == ["7"]


@pytest.mark.asyncio
async def test_arxiv_provider_respects_requested_domain_filter():
    provider = ArxivSearchProvider(fetcher=FakeFetcher(ATOM.encode()))
    assert await provider.search(
        SearchRequest("agents", domains=("example.org",))
    ) == ()


@pytest.mark.asyncio
async def test_arxiv_provider_rejects_http_status_content_type_and_bad_xml():
    with pytest.raises(ArxivSearchError, match="HTTP status"):
        await ArxivSearchProvider(
            fetcher=FakeFetcher(b"", status=503)
        ).search(SearchRequest("agents"))

    with pytest.raises(ArxivSearchError, match="content type"):
        await ArxivSearchProvider(
            fetcher=FakeFetcher(b"<feed/>", content_type="text/html")
        ).search(SearchRequest("agents"))

    with pytest.raises(ArxivSearchError, match="malformed Atom"):
        await ArxivSearchProvider(
            fetcher=FakeFetcher(b"<feed>")
        ).search(SearchRequest("agents"))


@pytest.mark.asyncio
async def test_arxiv_provider_rejects_dtd_and_entity_declarations():
    malicious = b'<!DOCTYPE feed [<!ENTITY x "boom">]><feed/>'
    with pytest.raises(ArxivSearchError, match="forbidden XML"):
        await ArxivSearchProvider(
            fetcher=FakeFetcher(malicious)
        ).search(SearchRequest("agents"))


def test_arxiv_provider_only_accepts_known_api_hosts_and_path():
    with pytest.raises(ValueError, match="host"):
        ArxivSearchProvider(
            fetcher=FakeFetcher(b""),
            api_url="https://example.org/api/query",
        )
    with pytest.raises(ValueError, match="api/query"):
        ArxivSearchProvider(
            fetcher=FakeFetcher(b""),
            api_url="https://export.arxiv.org/search",
        )
