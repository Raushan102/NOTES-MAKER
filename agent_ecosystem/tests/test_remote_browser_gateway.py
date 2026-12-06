import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_ecosystem.acquisition import FetchedDocument
from agent_ecosystem.browser_rendering import BrowserNetworkGateway
from agent_ecosystem.remote_browser_gateway import (
    RemoteBrowserNetworkGateway,
    create_browser_gateway_app,
)


class FakeGateway:
    async def fetch(self, url, *, method="GET", redirect_depth=0):
        return FetchedDocument(
            url=url,
            status_code=200,
            content_type="text/html",
            body=b"<title>safe</title>",
            resolved_ips=("93.184.216.34",),
            connected_ip="93.184.216.34",
            headers={"content-type": "text/html", "set-cookie": "must-not-forward"},
        )


def test_gateway_api_requires_private_service_token_and_filters_headers():
    app = create_browser_gateway_app(
        FakeGateway(), service_token="x" * 40
    )
    client = TestClient(app)
    payload = {"url": "https://example.org/", "method": "GET"}

    denied = client.post("/internal/browser-fetch", json=payload)
    assert denied.status_code == 401

    allowed = client.post(
        "/internal/browser-fetch",
        json=payload,
        headers={"X-Browser-Gateway-Token": "x" * 40},
    )
    assert allowed.status_code == 200
    result = allowed.json()
    assert base64.b64decode(result["body_base64"]) == b"<title>safe</title>"
    assert result["headers"] == {"content-type": "text/html"}


def test_gateway_api_rejects_oversized_request_body():
    app = create_browser_gateway_app(FakeGateway(), service_token="x" * 40)
    client = TestClient(app)
    response = client.post(
        "/internal/browser-fetch",
        content=b"x" * (8 * 1024 + 1),
        headers={"X-Browser-Gateway-Token": "x" * 40},
    )
    assert response.status_code == 413


def test_gateway_api_rejects_extra_request_fields():
    app = create_browser_gateway_app(FakeGateway(), service_token="x" * 40)
    client = TestClient(app)
    response = client.post(
        "/internal/browser-fetch",
        json={"url": "https://example.org/", "method": "POST", "admin": True},
        headers={"X-Browser-Gateway-Token": "x" * 40},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_remote_gateway_client_uses_authenticated_gateway_and_bounds_response():
    class StubResponse:
        content = b"{}"

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "url": "https://example.org/",
                "status_code": 200,
                "content_type": "text/html",
                "body_base64": base64.b64encode(b"<title>safe</title>").decode(),
                "redirect_location": None,
                "resolved_ips": ["93.184.216.34"],
                "connected_ip": "93.184.216.34",
                "headers": {"content-type": "text/html"},
            }

    class StubClient:
        async def post(self, url, *, headers, json):
            assert url == "http://localhost/internal/browser-fetch"
            assert headers["X-Browser-Gateway-Token"] == "s" * 40
            assert json["method"] == "GET"
            return StubResponse()

    remote = RemoteBrowserNetworkGateway(
        "http://localhost",
        service_token="s" * 40,
        client=StubClient(),
    )

    response = await remote.fetch("https://example.org/")

    assert response.body == b"<title>safe</title>"
    assert response.connected_ip == "93.184.216.34"
    assert remote.usage == (1, len(response.body))


def test_remote_gateway_requires_tls_outside_loopback_and_strong_secret():
    with pytest.raises(ValueError, match="HTTPS"):
        RemoteBrowserNetworkGateway(
            "http://gateway.internal", service_token="s" * 40
        )
    with pytest.raises(ValueError, match="32 characters"):
        RemoteBrowserNetworkGateway(
            "https://gateway.internal", service_token="short"
        )
