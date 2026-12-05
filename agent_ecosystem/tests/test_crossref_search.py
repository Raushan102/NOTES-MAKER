import json
from urllib.parse import parse_qs, urlsplit

import pytest

from agent_ecosystem.acquisition import FetchedDocument, SearchRequest
from agent_ecosystem.crossref_search import CrossrefSearchError, CrossrefSearchProvider


PAYLOAD = {
    "message": {
        "items": [
            {
                "DOI": "10.1234/example.paper",
                "title": ["A Reliable Study of Multi-Agent Systems"],
                "publisher": "Example Academic Press",
                "published-online": {"date-parts": [[2025, 3, 7]]},
                "author": [{"given": "Ada", "family": "Example"}],
            },
            {"DOI": "not-a-doi", "title": ["Invalid DOI record"]},
        ]
    }
}


class FakeFetcher:
    def __init__(self, body, *, status=200, content_type="application/json"):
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
async def test_crossref_search_normalizes_metadata_and_doi():
    fetcher = FakeFetcher(json.dumps(PAYLOAD).encode())
    provider = CrossrefSearchProvider(fetcher=fetcher)

    results = await provider.search(SearchRequest("multi-agent systems", max_results=4))

    assert len(results) == 1
    assert results[0].url == "https://doi.org/10.1234/example.paper"
    assert results[0].title == "A Reliable Study of Multi-Agent Systems"
    assert results[0].publisher == "Example Academic Press"
    assert results[0].published_at == "2025-03-07"
    params = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert params["query.bibliographic"] == ["multi-agent systems"]
    assert params["rows"] == ["4"]


@pytest.mark.asyncio
async def test_crossref_search_rejects_bad_status_content_type_and_json():
    with pytest.raises(CrossrefSearchError, match="HTTP status"):
        await CrossrefSearchProvider(
            fetcher=FakeFetcher(b"", status=503)
        ).search(SearchRequest("agents"))

    with pytest.raises(CrossrefSearchError, match="non-JSON"):
        await CrossrefSearchProvider(
            fetcher=FakeFetcher(b"{}", content_type="text/html")
        ).search(SearchRequest("agents"))

    with pytest.raises(CrossrefSearchError, match="invalid JSON"):
        await CrossrefSearchProvider(
            fetcher=FakeFetcher(b"{broken")
        ).search(SearchRequest("agents"))


@pytest.mark.asyncio
async def test_crossref_search_rejects_oversized_response():
    fetcher = FakeFetcher(json.dumps(PAYLOAD).encode())
    provider = CrossrefSearchProvider(fetcher=fetcher, max_response_bytes=10)
    with pytest.raises(CrossrefSearchError, match="size limit"):
        await provider.search(SearchRequest("agents"))


def test_crossref_provider_only_accepts_official_works_endpoint():
    with pytest.raises(ValueError, match="Crossref API URL"):
        CrossrefSearchProvider(
            fetcher=FakeFetcher(b""),
            api_url="https://example.org/works",
        )


@pytest.mark.asyncio
async def test_crossref_prefers_publisher_url_for_domain_filtering():
    payload = {
        "message": {
            "items": [{
                "DOI": "10.5555/journal.paper",
                "title": ["Publisher-hosted paper"],
                "URL": "https://journal.example.org/article/42",
                "publisher": "Journal Example",
            }]
        }
    }
    fetcher = FakeFetcher(json.dumps(payload).encode())
    provider = CrossrefSearchProvider(fetcher=fetcher)

    results = await provider.search(SearchRequest(
        "journal paper", domains=("journal.example.org",)
    ))

    assert len(results) == 1
    assert results[0].url == "https://journal.example.org/article/42"
