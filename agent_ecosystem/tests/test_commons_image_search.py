import json

import pytest

from agent_ecosystem.acquisition import FetchedDocument, SearchRequest
from agent_ecosystem.commons_image_search import CommonsImageSearchProvider


class FakeFetcher:
    def __init__(self, payload):
        self.payload = payload
        self.requested_url = None

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.requested_url = url
        return FetchedDocument(
            url=url,
            status_code=200,
            content_type="application/json",
            body=json.dumps(self.payload).encode("utf-8"),
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
        )


@pytest.mark.asyncio
async def test_commons_image_search_returns_direct_image_and_license_attribution():
    fetcher = FakeFetcher({
        "query": {
            "pages": [{
                "title": "File:DDA line example.png",
                "imageinfo": [{
                    "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/dda.png",
                    "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a1/dda.png/1400px-dda.png",
                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:DDA_line_example.png",
                    "extmetadata": {
                        "LicenseShortName": {"value": "CC BY-SA 4.0"},
                        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                        "Artist": {"value": "Example author"},
                        "ImageDescription": {"value": "<p>A line drawn on a pixel grid.</p>"},
                    },
                }],
            }]
        }
    })
    provider = CommonsImageSearchProvider(fetcher=fetcher)

    results = await provider.search(SearchRequest("DDA line drawing", max_results=4))

    assert len(results) == 1
    assert results[0].publisher == "Wikimedia Commons"
    metadata = json.loads(results[0].snippet)
    assert metadata["type"] == "reference_image"
    assert metadata["url"].startswith("https://upload.wikimedia.org/")
    assert metadata["source_url"].startswith("https://commons.wikimedia.org/")
    assert metadata["license"] == "CC BY-SA 4.0"
    assert metadata["creator"] == "Example author"
    assert metadata["alt_text"] == "A line drawn on a pixel grid."


@pytest.mark.asyncio
async def test_commons_image_search_skips_results_without_identified_license():
    fetcher = FakeFetcher({
        "query": {
            "pages": [{
                "title": "File:Unlicensed.png",
                "imageinfo": [{
                    "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/image.png",
                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Unlicensed.png",
                    "extmetadata": {
                        "LicenseShortName": {"value": "Unknown"},
                        "ImageDescription": {"value": "An image with no known license"},
                    },
                }],
            }]
        }
    })
    provider = CommonsImageSearchProvider(fetcher=fetcher)

    assert await provider.search(SearchRequest("unlicensed image")) == ()
