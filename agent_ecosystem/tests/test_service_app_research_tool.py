from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_ecosystem import service_app
from agent_ecosystem.policy import PolicyDenied
from agent_ecosystem.tools import ToolGrant


class FakeSearchClient:
    def __init__(self, *args, **kwargs):
        self.calls = []
        self.fetch_calls = []

    async def search(self, query, *, task_id, parent_task_id=None, providers=(), max_results=8):
        self.calls.append((query, task_id, parent_task_id, providers, max_results))
        return {
            "results": [{
                "citation_id": "a" * 16,
                "provider": "arxiv",
                "url": "https://arxiv.org/abs/1234.5678",
                "title": "A paper",
                "snippet": "A" * 5000,
                "publisher": "arXiv",
                "published_at": "2025-01-01",
            }],
            "provider_errors": {},
        }

    async def fetch_evidence(self, task_id, citation_ids):
        self.fetch_calls.append((task_id, citation_ids))
        return {"results": [{
            "citation_id": citation_ids[0],
            "url": "https://arxiv.org/abs/1234.5678",
            "title": "A paper", "publisher": "arXiv", "published_at": "2025-01-01",
            "content": "Full stored abstract", "content_sha256": "b" * 64,
            "robots_status": "allowed", "terms_status": "allowed", "metadata": {"provider": "arxiv"},
        }]}


@pytest.mark.asyncio
async def test_build_generation_bridge_registers_research_search_with_dual_grants(monkeypatch):
    captured = {}
    fake_search = FakeSearchClient()

    class FakeRegistryStore:
        def __init__(self, path):
            pass
        def get(self):
            return object()

    class FakeRouter:
        def __init__(self, registry, providers):
            pass

    class FakeAPIClient:
        def __init__(self, config):
            pass

    class FakeBridge:
        def __init__(self, **kwargs):
            captured["bridge"] = kwargs

    async def fake_run(*args, **kwargs):
        return {}

    def fake_runtime(**kwargs):
        captured["runtime"] = kwargs
        return SimpleNamespace(run=fake_run)

    monkeypatch.setattr(service_app, "ModelRegistryStore", FakeRegistryStore)
    monkeypatch.setattr(service_app, "build_langchain_providers", lambda registry, **kwargs: {})
    monkeypatch.setattr(service_app, "ModelRouter", FakeRouter)
    monkeypatch.setattr(service_app, "SQLiteCheckpointStore", lambda path: object())
    monkeypatch.setattr(service_app, "RemoteResearchSearchClient", lambda *a, **k: fake_search)
    monkeypatch.setattr(service_app, "NotesMakerAPIClient", FakeAPIClient)
    monkeypatch.setattr(service_app, "NotesMakerGenerationBridge", FakeBridge)
    monkeypatch.setattr(service_app, "build_default_agent_runtime", fake_runtime)

    settings = service_app.ServiceSettings(
        model_config_path=Path("models.toml"),
        notes_maker_api_base_url="https://notes.example.test",
        service_token="s" * 40,
        checkpoint_db_path=Path("runtime.sqlite3"),
        research_gateway_url="https://research.example.test",
        research_gateway_token="r" * 40,
    )
    service_app.build_generation_bridge(settings)

    tools = captured["runtime"]["worker_allowed_tools"]
    executor = captured["runtime"]["tool_executor"]
    assert tools == frozenset({"research.search", "research.fetch_evidence"})
    assert captured["bridge"]["allowed_tools"] == tools
    assert captured["runtime"]["master_allowed_tools"] == frozenset({"research.fetch_evidence"})

    result = await executor.invoke(
        "research.search",
        {"query": "agent orchestration", "providers": ["arxiv"], "max_results": 1},
        ToolGrant(role_tools=tools, task_tools=tools, task_id="task-a", parent_task_id="root-a"),
    )
    assert result["results"][0]["citation_id"] == "a" * 16
    assert len(result["results"][0]["snippet"]) == 2500
    assert fake_search.calls == [("agent orchestration", "task-a", "root-a", ("arxiv",), 1)]

    fetched = await executor.invoke(
        "research.fetch_evidence",
        {"citation_ids": ["a" * 16]},
        ToolGrant(role_tools=tools, task_tools=tools, task_id="task-a"),
    )
    assert fetched["results"][0]["content"] == "Full stored abstract"

    master_fetched = await executor.invoke(
        "research.fetch_evidence",
        {"citation_ids": ["a" * 16]},
        ToolGrant(
            role_tools=tools,
            task_tools=tools,
            task_id="master-role-task",
            parent_task_id="root-a",
            role_name="master",
        ),
    )
    assert master_fetched["results"][0]["content"] == "Full stored abstract"
    assert fake_search.fetch_calls == [
        ("task-a", ("a" * 16,)),
        ("root-a", ("a" * 16,)),
    ]

    with pytest.raises(PermissionError, match="trusted task context"):
        await executor.invoke(
            "research.fetch_evidence",
            {"citation_ids": ["a" * 16]},
            ToolGrant(role_tools=tools, task_tools=tools),
        )

    with pytest.raises(ValueError, match="provider selection"):
        await executor.invoke(
            "research.search",
            {"query": "agents", "providers": ["unknown"]},
            ToolGrant(role_tools=tools, task_tools=tools, task_id="task-a"),
        )

    with pytest.raises(PolicyDenied):
        await executor.invoke(
            "research.search",
            {"query": "agents"},
            ToolGrant(role_tools=tools, task_tools=frozenset()),
        )
