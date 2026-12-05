import pytest

from agent_ecosystem.acquisition import (
    FetchedDocument,
    PermissionStatus,
    ResearchAcquisitionService,
)
from agent_ecosystem.browser_rendering import (
    BrowserNetworkGateway,
    BrowserRenderLimits,
)
from agent_ecosystem.research import ResearchPolicy, ResearchPolicyDenied


class PermissionChecker:
    async def check(self, url):
        return PermissionStatus.ALLOWED, PermissionStatus.ALLOWED


class RateLimiter:
    def __init__(self):
        self.domains = []

    async def acquire(self, domain):
        self.domains.append(domain)


class FakeFetcher:
    def __init__(self, *, body=b"resource", status=200):
        self.body = body
        self.status = status
        self.calls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append((url, max_bytes, timeout_seconds))
        return FetchedDocument(
            url=url,
            status_code=self.status,
            content_type="text/plain",
            body=self.body,
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
        )


class UnusedSearch:
    async def search(self, request):
        return ()


def gateway(fetcher=None, limits=None):
    fetcher = fetcher or FakeFetcher()
    limiter = RateLimiter()
    acquisition = ResearchAcquisitionService(
        policy=ResearchPolicy(
            allowed_domains=frozenset({"example.org"}),
            max_document_bytes=1000,
        ),
        search_provider=UnusedSearch(),
        permission_checker=PermissionChecker(),
        rate_limiter=limiter,
        fetcher=fetcher,
        extractors=(),
    )
    return BrowserNetworkGateway(acquisition, limits=limits), fetcher, limiter


@pytest.mark.asyncio
async def test_gateway_fetches_only_through_policy_and_pinned_fetcher():
    browser, fetcher, limiter = gateway()
    response = await browser.fetch("https://example.org/page")

    assert response.body == b"resource"
    assert fetcher.calls[0][0] == "https://example.org/page"
    assert limiter.domains == ["example.org"]
    assert browser.usage == (1, len(b"resource"))


@pytest.mark.asyncio
async def test_gateway_rejects_private_hosts_and_unapproved_domains():
    browser, fetcher, _ = gateway()
    with pytest.raises(ResearchPolicyDenied):
        await browser.fetch("http://127.0.0.1/admin")
    with pytest.raises(ResearchPolicyDenied):
        await browser.fetch("https://not-allowed.example/page")
    assert fetcher.calls == []


@pytest.mark.asyncio
async def test_gateway_rejects_unsafe_methods_and_redirect_depth():
    browser, fetcher, _ = gateway(limits=BrowserRenderLimits(max_redirects=1))
    with pytest.raises(ResearchPolicyDenied, match="GET and HEAD"):
        await browser.fetch("https://example.org/page", method="POST")
    with pytest.raises(ResearchPolicyDenied, match="redirect limit"):
        await browser.fetch("https://example.org/page", redirect_depth=2)
    assert fetcher.calls == []


@pytest.mark.asyncio
async def test_gateway_enforces_total_request_and_byte_budgets():
    browser, fetcher, _ = gateway(
        fetcher=FakeFetcher(body=b"12345"),
        limits=BrowserRenderLimits(max_requests=1, max_total_bytes=4),
    )
    with pytest.raises(ResearchPolicyDenied, match="total transfer"):
        await browser.fetch("https://example.org/page")
    with pytest.raises(ResearchPolicyDenied, match="request-count"):
        await browser.fetch("https://example.org/second")
    assert browser.usage[0] == 2
