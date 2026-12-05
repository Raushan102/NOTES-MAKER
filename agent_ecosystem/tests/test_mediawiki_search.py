import json
from urllib.parse import parse_qs, urlsplit

import pytest

from agent_ecosystem.acquisition import FetchedDocument, SearchRequest
from agent_ecosystem.mediawiki_search import MediaWikiSearchProvider, SearchProviderError


class FakeFetcher:
    def __init__(self, payload, *, status=200, content_type="application/json"):
        self.payload = payload
        self.status = status
        self.content_type = content_type
        self.calls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append((url, max_bytes, timeout_seconds))
        return FetchedDocument(
            url=url,
            status_code=self.status,
            content_type=self.content_type,
            body=self.payload,
            resolved_ips=("208.80.154.224",),
            connected_ip="208.80.154.224",
        )


@pytest.mark.asyncio
async def test_mediawiki_provider_builds_api_request_and_normalizes_results():
    payload = json.dumps({
        "query": {
            "search": [
                {
                    "title": "Computer graphics",
                    "snippet": "A <span class='searchmatch'>computer</span> graphics field.",
                },
                {"title": "Rasterization", "snippet": "Converts shapes to pixels."},
            ]
        }
    }).encode()
    fetcher = FakeFetcher(payload)
    provider = MediaWikiSearchProvider(fetcher=fetcher)

    results = await provider.search(SearchRequest("computer graphics", max_results=5))

    assert len(results) == 2
    assert results[0].url == "https://en.wikipedia.org/wiki/Computer_graphics"
    assert results[0].title == "Computer graphics"
    assert results[0].snippet == "A computer graphics field."
    assert results[0].publisher == "en.wikipedia.org"
    query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert query["action"] == ["query"]
    assert query["list"] == ["search"]
    assert query["srsearch"] == ["computer graphics"]
    assert query["srlimit"] == ["5"]


@pytest.mark.asyncio
async def test_mediawiki_provider_respects_result_domain_filter():
    payload = json.dumps({"query": {"search": [{"title": "Topic", "snippet": "Text"}]}}).encode()
    provider = MediaWikiSearchProvider(fetcher=FakeFetcher(payload))
    results = await provider.search(SearchRequest("topic", domains=("example.org",)))
    assert results == ()


@pytest.mark.asyncio
async def test_mediawiki_provider_rejects_bad_status_content_type_and_json():
    with pytest.raises(SearchProviderError, match="HTTP status"):
        await MediaWikiSearchProvider(
            fetcher=FakeFetcher(b"{}", status=503)
        ).search(SearchRequest("topic"))

    with pytest.raises(SearchProviderError, match="non-JSON"):
        await MediaWikiSearchProvider(
            fetcher=FakeFetcher(b"{}", content_type="text/html")
        ).search(SearchRequest("topic"))

    with pytest.raises(SearchProviderError, match="invalid JSON"):
        await MediaWikiSearchProvider(
            fetcher=FakeFetcher(b"not-json")
        ).search(SearchRequest("topic"))


def test_mediawiki_provider_requires_action_api_endpoint():
    with pytest.raises(ValueError, match="w/api.php"):
        MediaWikiSearchProvider(
            fetcher=FakeFetcher(b"{}"),
            api_url="https://example.org/search",
        )
