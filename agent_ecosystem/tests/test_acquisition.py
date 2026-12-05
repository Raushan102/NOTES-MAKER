import pytest

from agent_ecosystem.acquisition import (
    ExtractedDocument,
    FetchedDocument,
    ResearchAcquisitionService,
    SearchRequest,
    SearchResult,
)
from agent_ecosystem.research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchPolicyDenied,
)


class FakeSearch:
    async def search(self, request):
        return (
            SearchResult("https://example.org/a#part", "Allowed"),
            SearchResult("http://127.0.0.1/private", "Private"),
            SearchResult("https://blocked.test/a", "Blocked"),
        )


class FakePermissions:
    async def check(self, url):
        return PermissionStatus.ALLOWED, PermissionStatus.ALLOWED


class FakeLimiter:
    def __init__(self):
        self.domains = []

    async def acquire(self, domain):
        self.domains.append(domain)


class FakeFetcher:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.urls.append(url)
        response = self.responses.pop(0)
        assert len(response.body) <= max_bytes
        return response


class TextExtractor:
    def supports(self, content_type):
        return content_type == "text/plain"

    def extract(self, body, content_type):
        return ExtractedDocument(body.decode(), content_type)


def response(url, status=200, body=b"Evidence", redirect=None):
    return FetchedDocument(
        url=url,
        status_code=status,
        content_type="text/plain",
        body=body,
        redirect_location=redirect,
        resolved_ips=("93.184.216.34",),
        connected_ip="93.184.216.34",
    )


def service(fetcher, limiter=None, max_redirects=5):
    return ResearchAcquisitionService(
        policy=ResearchPolicy(
            allowed_domains=frozenset({"example.org"}),
            blocked_domains=frozenset({"blocked.test"}),
        ),
        search_provider=FakeSearch(),
        permission_checker=FakePermissions(),
        rate_limiter=limiter or FakeLimiter(),
        fetcher=fetcher,
        extractors=(TextExtractor(),),
        max_redirects=max_redirects,
    )


@pytest.mark.asyncio
async def test_search_filters_private_and_non_allowlisted_destinations():
    results = await service(FakeFetcher([])).search(SearchRequest("topic"))
    assert [item.title for item in results] == ["Allowed"]
    assert results[0].url == "https://example.org/a"


@pytest.mark.asyncio
async def test_acquisition_checks_policy_rate_limit_and_preserves_evidence():
    limiter = FakeLimiter()
    app = service(FakeFetcher([response("https://example.org/article")]), limiter)
    result = await app.acquire("https://example.org/article")

    assert result.extracted.text == "Evidence"
    assert result.source.content == "Evidence"
    assert limiter.domains == ["example.org"]
    assert result.source.robots_status == PermissionStatus.ALLOWED


@pytest.mark.asyncio
async def test_redirect_is_reauthorized_and_private_target_is_rejected():
    fetcher = FakeFetcher([
        FetchedDocument(
            url="https://example.org/start",
            status_code=302,
            content_type="text/plain",
            redirect_location="http://127.0.0.1/admin",
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
        )
    ])
    with pytest.raises(ResearchPolicyDenied):
        await service(fetcher).acquire("https://example.org/start")
    assert len(fetcher.urls) == 1


@pytest.mark.asyncio
async def test_redirect_to_unapproved_domain_is_rejected_before_second_request():
    fetcher = FakeFetcher([
        FetchedDocument(
            url="https://example.org/start",
            status_code=302,
            content_type="text/plain",
            redirect_location="https://other.example.net/article",
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
        )
    ])
    with pytest.raises(ResearchPolicyDenied):
        await service(fetcher).acquire("https://example.org/start")
    assert len(fetcher.urls) == 1


@pytest.mark.asyncio
async def test_fetcher_must_report_public_pinned_connection():
    bad = FetchedDocument(
        url="https://example.org/article",
        status_code=200,
        content_type="text/plain",
        body=b"data",
        resolved_ips=("127.0.0.1",),
        connected_ip="127.0.0.1",
    )
    with pytest.raises(ResearchPolicyDenied, match="non-public"):
        await service(FakeFetcher([bad])).acquire("https://example.org/article")


@pytest.mark.asyncio
async def test_redirect_loop_and_unsupported_content_are_rejected():
    loop = FetchedDocument(
        url="https://example.org/a",
        status_code=302,
        content_type="text/plain",
        redirect_location="/a",
        resolved_ips=("93.184.216.34",),
        connected_ip="93.184.216.34",
    )
    with pytest.raises(Exception, match="Redirect loop"):
        await service(FakeFetcher([loop, loop])).acquire("https://example.org/a")

    pdf = FetchedDocument(
        url="https://example.org/file.pdf",
        status_code=200,
        content_type="application/pdf",
        body=b"%PDF",
        resolved_ips=("93.184.216.34",),
        connected_ip="93.184.216.34",
    )
    with pytest.raises(Exception, match="No trusted extractor"):
        await service(FakeFetcher([pdf])).acquire("https://example.org/file.pdf")
