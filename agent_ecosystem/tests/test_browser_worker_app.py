from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_ecosystem.browser_worker_app import (
    BrowserWorkerSettings,
    create_browser_worker_app,
)


class FakeRenderer:
    async def render(self, url):
        return SimpleNamespace(
            text="rendered page text",
            content_type="text/html",
            metadata={"final_url": url},
        )


def settings(**overrides):
    values = {
        "gateway_url": "https://gateway.private",
        "gateway_token": "g" * 40,
        "worker_token": "w" * 40,
    }
    values.update(overrides)
    return BrowserWorkerSettings(**values)


def test_browser_worker_endpoint_requires_its_own_token():
    app = create_browser_worker_app(settings(), renderer_override=FakeRenderer())
    with TestClient(app) as client:
        denied = client.post(
            "/internal/render", json={"url": "https://example.org/"}
        )
        assert denied.status_code == 401

        accepted = client.post(
            "/internal/render",
            json={"url": "https://example.org/"},
            headers={"X-Browser-Worker-Token": "w" * 40},
        )
        assert accepted.status_code == 200
        assert accepted.json()["text"] == "rendered page text"


def test_browser_worker_rejects_extra_request_fields():
    app = create_browser_worker_app(settings(), renderer_override=FakeRenderer())
    with TestClient(app) as client:
        response = client.post(
            "/internal/render",
            json={"url": "https://example.org/", "access_token": "should-not-be-accepted"},
            headers={"X-Browser-Worker-Token": "w" * 40},
        )
        assert response.status_code == 422


def test_browser_worker_rejects_oversized_request_body():
    app = create_browser_worker_app(settings(), renderer_override=FakeRenderer())
    with TestClient(app) as client:
        response = client.post(
            "/internal/render",
            content=b"x" * (8 * 1024 + 1),
            headers={"X-Browser-Worker-Token": "w" * 40},
        )
    assert response.status_code == 413


def test_browser_worker_requires_tls_for_remote_gateway_and_strong_tokens():
    with pytest.raises(ValueError, match="HTTPS"):
        settings(gateway_url="http://gateway.private")
    with pytest.raises(ValueError, match="32 characters"):
        settings(worker_token="short")


def test_browser_worker_settings_reject_unbounded_or_invalid_limits():
    with pytest.raises(ValueError, match="concurrency"):
        settings(max_concurrent_renders=0)
    with pytest.raises(ValueError, match="byte and timeout"):
        settings(max_total_bytes=0)
