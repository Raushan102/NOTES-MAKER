from __future__ import annotations

import pytest

from agent_ecosystem.acquisition import FetchedDocument
from agent_ecosystem.live_provider_smoke import (
    LiveSmokePolicyError,
    RobotsAndTermsGuardedFetcher,
    TARGETS,
)


class FakeTransport:
    def __init__(self, robots_body=b"User-agent: *\\nAllow: /\\n", robots_status=200):
        self.robots_body = robots_body
        self.robots_status = robots_status
        self.calls = []

    async def fetch(self, url, *, max_bytes, timeout_seconds):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return FetchedDocument(
                url=url,
                status_code=self.robots_status,
                content_type="text/plain",
                body=self.robots_body,
                resolved_ips=("208.80.154.224",),
                connected_ip="208.80.154.224",
            )
        return FetchedDocument(
            url=url,
            status_code=200,
            content_type="application/json",
            body=b"{}",
            resolved_ips=("208.80.154.224",),
            connected_ip="208.80.154.224",
        )


@pytest.mark.asyncio
async def test_guarded_fetcher_checks_robots_before_provider_api_call():
    transport = FakeTransport()
    guarded = RobotsAndTermsGuardedFetcher(
        transport=transport,
        targets=(TARGETS["mediawiki"],),
        terms_review_confirmed=True,
    )
    response = await guarded.fetch(
        "https://en.wikipedia.org/w/api.php?action=query",
        max_bytes=1024,
        timeout_seconds=3,
    )
    assert response.status_code == 200
    assert transport.calls == [
        "https://en.wikipedia.org/robots.txt",
        "https://en.wikipedia.org/w/api.php?action=query",
    ]


@pytest.mark.asyncio
async def test_guarded_fetcher_fails_closed_when_robots_disallows_api_path():
    transport = FakeTransport(
        robots_body=b"User-agent: *\\nDisallow: /w/api.php\\n"
    )
    guarded = RobotsAndTermsGuardedFetcher(
        transport=transport,
        targets=(TARGETS["mediawiki"],),
        terms_review_confirmed=True,
    )
    with pytest.raises(LiveSmokePolicyError, match="disallows"):
        await guarded.fetch(
            "https://en.wikipedia.org/w/api.php?action=query",
            max_bytes=1024,
            timeout_seconds=3,
        )
    assert len(transport.calls) == 1


def test_guarded_fetcher_requires_explicit_terms_review():
    with pytest.raises(LiveSmokePolicyError, match="confirm-api-terms"):
        RobotsAndTermsGuardedFetcher(
            transport=FakeTransport(),
            targets=(TARGETS["arxiv"],),
            terms_review_confirmed=False,
        )


@pytest.mark.asyncio
async def test_guarded_fetcher_rejects_unlisted_hosts_paths_and_plain_http():
    guarded = RobotsAndTermsGuardedFetcher(
        transport=FakeTransport(),
        targets=(TARGETS["crossref"],),
        terms_review_confirmed=True,
    )
    for url in (
        "https://example.org/works",
        "https://api.crossref.org/other",
        "http://api.crossref.org/works",
    ):
        with pytest.raises(PermissionError):
            await guarded.fetch(url, max_bytes=1024, timeout_seconds=3)


@pytest.mark.asyncio
async def test_guarded_fetcher_fails_closed_when_robots_server_is_unavailable():
    transport = FakeTransport(robots_status=503)
    guarded = RobotsAndTermsGuardedFetcher(
        transport=transport,
        targets=(TARGETS["crossref"],),
        terms_review_confirmed=True,
    )
    with pytest.raises(LiveSmokePolicyError, match="Cannot establish robots"):
        await guarded.fetch(
            "https://api.crossref.org/works?rows=1",
            max_bytes=1024,
            timeout_seconds=3,
        )
