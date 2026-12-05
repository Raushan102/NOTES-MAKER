from urllib.parse import urlsplit

import httpx
import pytest

from agent_ecosystem.acquisition import FetchedDocument
from agent_ecosystem.browser_gateway_service import (
    BrowserGatewaySettings,
    RobotsAndTermsChecker,
    create_browser_gateway_service,
)
from agent_ecosystem.acquisition import PermissionStatus


class FakeFetcher:
    def __init__(self, robots_body=b"User-agent: *\nAllow: /", robots_status=200):
        self.robots_body = robots_body
        self.robots_status = robots_status
        self.calls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append(url)
        is_robots = url.endswith("/robots.txt")
        return FetchedDocument(
            url=url,
            status_code=self.robots_status if is_robots else 200,
            content_type="text/plain",
            body=self.robots_body if is_robots else b"resource",
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
        )


@pytest.mark.asyncio
async def test_robots_and_terms_checker_requires_both_permissions():
    fetcher = FakeFetcher(robots_body="User-agent: *\nDisallow: /private".encode())
    checker = RobotsAndTermsChecker(
        fetcher, approved_terms_domains=frozenset({"example.org"})
    )

    public_robots, public_terms = await checker.check("https://example.org/public")
    private_robots, private_terms = await checker.check("https://example.org/private")
    other_robots, other_terms = await checker.check("https://sub.example.org/public")

    assert public_robots == PermissionStatus.ALLOWED
    assert public_terms == PermissionStatus.ALLOWED
    assert private_robots == PermissionStatus.DISALLOWED
    assert private_terms == PermissionStatus.ALLOWED
    assert other_robots == PermissionStatus.ALLOWED
    assert other_terms == PermissionStatus.ALLOWED
    assert fetcher.calls.count("https://example.org/robots.txt") == 1


@pytest.mark.asyncio
async def test_robots_unavailable_4xx_is_permitted_but_server_error_fails_closed():
    unavailable = RobotsAndTermsChecker(
        FakeFetcher(robots_status=404),
        approved_terms_domains=frozenset({"example.org"}),
    )
    server_error = RobotsAndTermsChecker(
        FakeFetcher(robots_status=503),
        approved_terms_domains=frozenset({"example.org"}),
    )
    assert (await unavailable.check("https://example.org/"))[0] == PermissionStatus.ALLOWED
    assert (await server_error.check("https://example.org/"))[0] == PermissionStatus.DISALLOWED


def test_gateway_requires_explicit_allowlist_and_manual_terms_approval():
    with pytest.raises(ValueError, match="explicit research domain"):
        BrowserGatewaySettings(service_token="x" * 40, allowed_domains=frozenset(), terms_approved_domains=frozenset())
    with pytest.raises(ValueError, match="within the research allow-list"):
        BrowserGatewaySettings(
            service_token="x" * 40,
            allowed_domains=frozenset({"example.org"}),
            terms_approved_domains=frozenset({"other.org"}),
        )


@pytest.mark.asyncio
async def test_gateway_service_bootstraps_with_explicit_domain_and_terms_policy(tmp_path):
    fetcher = FakeFetcher()
    settings = BrowserGatewaySettings(
        service_token="g" * 40,
        allowed_domains=frozenset({"example.org"}),
        terms_approved_domains=frozenset({"example.org"}),
        evidence_db_path=str(tmp_path / "gateway" / "evidence.sqlite3"),
    )
    app = create_browser_gateway_service(settings, fetcher=fetcher)
    assert (tmp_path / "gateway" / "evidence.sqlite3").exists()
    assert app.title == "Private Browser Network Gateway"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        response = await client.post(
            "/internal/research-search",
            json={"query": "agents", "task_id": "task-a"},
        )
    assert response.status_code == 401
