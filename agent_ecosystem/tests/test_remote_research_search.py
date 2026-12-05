import httpx
import pytest
from fastapi import FastAPI

from agent_ecosystem.research import PermissionStatus, ResearchPolicy, ResearchSource, ResearchSourceRegistry

from agent_ecosystem.remote_research_search import (
    RemoteResearchSearchClient,
    create_research_search_router,
)


class Catalog:
    def __init__(self):
        self.calls = []
        self.registry = ResearchSourceRegistry()
        self.policy = ResearchPolicy(allowed_domains=frozenset({"arxiv.org"}))
        item = self.registry.add(ResearchSource(
            url="https://arxiv.org/abs/1234.5678", title="Agent systems",
            publisher="arXiv", content="Stored abstract",
            robots_status=PermissionStatus.ALLOWED, terms_status=PermissionStatus.ALLOWED,
        ), self.policy)
        self.source = item
        self.registry.associate_task("task-a", item.citation_id)
        self.registry.associate_task("root-a", item.citation_id)

    async def search(self, query, *, provider_names=None, max_results=10, task_id=None, parent_task_id=None):
        self.calls.append((query, provider_names, max_results, task_id, parent_task_id))
        return type("Response", (), {
            "results": (type("Entry", (), {
                "citation_id": self.source.citation_id,
                "provider": "academic",
                "url": "https://arxiv.org/abs/1234.5678",
                "title": "Agent systems",
                "snippet": "Abstract",
                "publisher": "arXiv",
                "published_at": "2025-01-01",
            })(),),
            "provider_errors": {"reference": "TimeoutError"},
        })()


@pytest.mark.asyncio
async def test_private_search_gateway_auth_and_response_contract():
    catalog = Catalog()
    app = FastAPI()
    app.include_router(create_research_search_router(catalog, service_token="t" * 40))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        denied = await client.post("/internal/research-search", json={"query": "agents", "task_id": "task-a"})
        assert denied.status_code == 401
        invalid = await client.post(
            "/internal/research-search",
            headers={"X-Research-Gateway-Token": "t" * 40},
            json={"query": "agents", "task_id": "task-a", "unexpected": True},
        )
        assert invalid.status_code == 422
        ok = await client.post(
            "/internal/research-search",
            headers={"X-Research-Gateway-Token": "t" * 40},
            json={"query": "agents", "task_id": "task-a", "providers": ["academic"], "max_results": 3},
        )
    assert ok.status_code == 200
    data = ok.json()
    assert data["results"][0]["citation_id"] == catalog.source.citation_id
    assert data["provider_errors"] == {"reference": "TimeoutError"}
    assert catalog.calls == [("agents", ("academic",), 3, "task-a", None)]


def test_search_client_rejects_unsafe_gateway_and_weak_secret():
    with pytest.raises(ValueError, match="HTTPS"):
        RemoteResearchSearchClient("http://example.com", service_token="t" * 40)
    with pytest.raises(ValueError, match="32"):
        RemoteResearchSearchClient("http://localhost:8000", service_token="short")


@pytest.mark.asyncio
async def test_remote_search_client_validates_and_bounds_results():
    app = FastAPI()
    catalog = Catalog()
    app.include_router(create_research_search_router(catalog, service_token="t" * 40))
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://gateway")
    remote = RemoteResearchSearchClient(
        "http://localhost:8000", service_token="t" * 40, client=client
    )
    result = await remote.search("agent orchestration", task_id="task-a", providers=("academic",), max_results=3)
    assert result["results"][0]["provider"] == "academic"
    assert result["provider_errors"]["reference"] == "TimeoutError"
    evidence = await remote.fetch_evidence("task-a", (catalog.source.citation_id,))
    assert evidence["results"][0]["content"] == "Stored abstract"
    await client.aclose()


@pytest.mark.asyncio
async def test_remote_search_client_rejects_oversized_or_malformed_result():
    app = FastAPI()
    @app.post("/internal/research-search")
    async def oversized():
        return {"results": [{"bad": "shape"}], "provider_errors": {}}
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://gateway")
    remote = RemoteResearchSearchClient(
        "http://localhost:8000", service_token="t" * 40, client=client
    )
    with pytest.raises(ValueError, match="malformed"):
        await remote.search("agents", task_id="task-a")
    await client.aclose()



@pytest.mark.asyncio
async def test_evidence_gateway_only_returns_sources_linked_to_the_requested_task():
    catalog = Catalog()
    app = FastAPI()
    app.include_router(create_research_search_router(catalog, service_token="t" * 40))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        headers = {"X-Research-Gateway-Token": "t" * 40}
        allowed = await client.post(
            "/internal/research-evidence",
            headers=headers,
            json={"task_id": "task-a", "citation_ids": [catalog.source.citation_id]},
        )
        denied = await client.post(
            "/internal/research-evidence",
            headers=headers,
            json={"task_id": "task-b", "citation_ids": [catalog.source.citation_id]},
        )
        parent_access = await client.post(
            "/internal/research-evidence",
            headers=headers,
            json={"task_id": "root-a", "citation_ids": [catalog.source.citation_id]},
        )
        invalid = await client.post(
            "/internal/research-evidence",
            headers=headers,
            json={"task_id": "task-a", "citation_ids": [catalog.source.citation_id, catalog.source.citation_id]},
        )
    assert allowed.status_code == 200
    assert allowed.json()["results"][0]["content"] == "Stored abstract"
    assert denied.status_code == 404
    assert parent_access.status_code == 200
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_search_gateway_persists_result_under_trusted_task_id():
    catalog = Catalog()
    app = FastAPI()
    app.include_router(create_research_search_router(catalog, service_token="t" * 40))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        response = await client.post(
            "/internal/research-search",
            headers={"X-Research-Gateway-Token": "t" * 40},
            json={"query": "agents", "task_id": "task-a"},
        )
    assert response.status_code == 200
    assert catalog.calls[-1] == ("agents", None, 8, "task-a", None)


@pytest.mark.asyncio
async def test_remote_search_client_enforces_response_limit_during_streaming():
    app = FastAPI()

    @app.post("/internal/research-search")
    async def oversized():
        return {"results": [], "provider_errors": {"provider": "x" * 4096}}

    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://gateway")
    remote = RemoteResearchSearchClient(
        "http://localhost:8000",
        service_token="t" * 40,
        max_response_bytes=1024,
        client=client,
    )
    with pytest.raises(ValueError, match="configured limit"):
        await remote.search("agents", task_id="task-a")
    await client.aclose()
