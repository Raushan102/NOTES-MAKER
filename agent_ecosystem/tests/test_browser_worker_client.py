import json

import httpx
import pytest

from agent_ecosystem.browser_worker_client import BrowserWorkerClient
from agent_ecosystem.research import ResearchPolicyDenied


@pytest.mark.asyncio
async def test_browser_worker_client_uses_worker_token_and_returns_extracted_content():
    observed = {}

    async def handler(request):
        observed["path"] = request.url.path
        observed["token"] = request.headers.get("X-Browser-Worker-Token")
        observed["payload"] = json.loads(request.content)
        return httpx.Response(200, json={
            "text": "Extracted public page",
            "content_type": "text/html",
            "metadata": {"title": "Example"},
        })

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    worker = BrowserWorkerClient(
        "https://browser-worker.internal",
        worker_token="w" * 40,
        client=client,
    )
    result = await worker.render("https://example.org/article")

    assert result.text == "Extracted public page"
    assert observed == {
        "path": "/internal/render",
        "token": "w" * 40,
        "payload": {"url": "https://example.org/article"},
    }
    await client.aclose()


@pytest.mark.asyncio
async def test_browser_worker_client_rejects_private_destination_before_network_call():
    worker = BrowserWorkerClient(
        "https://browser-worker.internal",
        worker_token="w" * 40,
        client=httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={})
        )),
    )
    with pytest.raises(ResearchPolicyDenied):
        await worker.render("http://127.0.0.1/admin")
    await worker._client.aclose()


@pytest.mark.asyncio
async def test_browser_worker_client_rejects_oversized_response():
    async def handler(_request):
        return httpx.Response(200, content=b"x" * 200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    worker = BrowserWorkerClient(
        "https://browser-worker.internal",
        worker_token="w" * 40,
        max_response_bytes=100,
        client=client,
    )
    with pytest.raises(ValueError, match="response exceeds"):
        await worker.render("https://example.org")
    await client.aclose()
