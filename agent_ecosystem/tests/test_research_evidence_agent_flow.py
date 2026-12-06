import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agent_ecosystem.base_agent import BaseAgent
from agent_ecosystem.models import ModelRegistry, ModelResponse, ModelRouter
from agent_ecosystem.policy import ToolDefinition
from agent_ecosystem.research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchSource,
)
from agent_ecosystem.remote_research_search import (
    RemoteResearchSearchClient,
    create_research_search_router,
)
from agent_ecosystem.sqlite_evidence import SQLiteResearchSourceRegistry
from agent_ecosystem.tasks import Task
from agent_ecosystem.tools import ToolContext, ToolExecutor


CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


class SequenceProvider:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    async def generate(self, model_id, request):
        value = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return ModelResponse(
            content=value,
            provider="fake",
            model_id=model_id,
            metadata={"model_key": "demo_reasoning"},
        )


class EvidenceCatalog:
    def __init__(self, registry, source):
        self.registry = registry
        self.source = source

    async def search(
        self, query, *, provider_names=None, max_results=10,
        task_id=None, parent_task_id=None,
    ):
        self.registry.associate_task(task_id, self.source.citation_id)
        if parent_task_id:
            self.registry.associate_task(parent_task_id, self.source.citation_id)
        result = SimpleNamespace(
            citation_id=self.source.citation_id,
            provider="arxiv",
            url=self.source.url,
            title=self.source.title,
            snippet="A short abstract preview",
            publisher=self.source.publisher,
            published_at=self.source.published_at,
        )
        return SimpleNamespace(results=(result,), provider_errors={})


def _tool_call(name, arguments):
    return json.dumps({"type": "tool_call", "tool": name, "arguments": arguments})


@pytest.mark.asyncio
async def test_worker_search_fetch_master_parent_fetch_and_sibling_isolation(tmp_path):
    policy = ResearchPolicy(allowed_domains=frozenset({"arxiv.org"}))
    registry = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    source = registry.add(
        ResearchSource(
            url="https://arxiv.org/abs/1234.5678",
            title="Evidence for agent orchestration",
            publisher="arXiv",
            published_at="2025-01-01",
            content="The complete stored abstract used for synthesis.",
            content_type="text/plain",
            robots_status=PermissionStatus.ALLOWED,
            terms_status=PermissionStatus.ALLOWED,
        ),
        policy,
    )
    catalog = EvidenceCatalog(registry, source)
    app = FastAPI()
    app.include_router(
        create_research_search_router(catalog, service_token="g" * 40)
    )
    transport = httpx.ASGITransport(app=app)
    http_client = httpx.AsyncClient(transport=transport, base_url="http://gateway")
    remote = RemoteResearchSearchClient(
        "http://localhost:8000",
        service_token="g" * 40,
        client=http_client,
    )

    tools = frozenset({"research.search", "research.fetch_evidence"})
    executor = ToolExecutor()

    async def search_handler(arguments, context: ToolContext):
        return await remote.search(
            arguments["query"],
            task_id=context.task_id,
            parent_task_id=context.parent_task_id,
            providers=("arxiv",),
            max_results=1,
        )

    async def fetch_handler(arguments, context: ToolContext):
        scope = (
            context.parent_task_id
            if context.role_name == "master" and context.parent_task_id
            else context.task_id
        )
        return await remote.fetch_evidence(scope, tuple(arguments["citation_ids"]))

    executor.register(
        ToolDefinition("research.search", "Search approved academic sources"),
        search_handler,
    )
    executor.register(
        ToolDefinition("research.fetch_evidence", "Fetch task-authorized source evidence"),
        fetch_handler,
    )

    worker_provider = SequenceProvider(
        _tool_call("research.search", {"query": "agent orchestration"}),
        _tool_call("research.fetch_evidence", {"citation_ids": [source.citation_id]}),
        json.dumps({"type": "final", "content": "The source supports the finding."}),
    )
    router = ModelRouter(
        ModelRegistry.from_toml(CONFIG),
        {"fake": worker_provider, "backup": worker_provider},
    )
    worker = BaseAgent(
        name="worker",
        description="Research worker",
        model_role="worker",
        model_router=router,
        system_instruction="Research using the approved evidence tools.",
        allowed_tools=tools,
        tool_executor=executor,
    )
    worker_result = await worker.run(
        Task(
            "Research agent orchestration",
            {},
            task_id="worker-task",
            parent_task_id="root-task",
            allowed_tools=tools,
        )
    )
    assert worker_result["content"] == "The source supports the finding."
    assert worker_result["tool_calls"] == 2

    master_provider = SequenceProvider(
        _tool_call("research.fetch_evidence", {"citation_ids": [source.citation_id]}),
        json.dumps({"type": "final", "content": "Master verified the worker's source."}),
    )
    master_router = ModelRouter(
        ModelRegistry.from_toml(CONFIG),
        {"fake": master_provider, "backup": master_provider},
    )
    master = BaseAgent(
        name="master",
        description="Synthesis role",
        model_role="master",
        model_router=master_router,
        system_instruction="Retrieve evidence gathered by child workers.",
        allowed_tools=frozenset({"research.fetch_evidence"}),
        tool_executor=executor,
    )
    master_result = await master.run(
        Task(
            "Synthesize worker research",
            {},
            task_id="master-role-task",
            parent_task_id="root-task",
            allowed_tools=frozenset({"research.fetch_evidence"}),
        )
    )
    assert master_result["content"] == "Master verified the worker's source."

    sibling_provider = SequenceProvider(
        _tool_call("research.fetch_evidence", {"citation_ids": [source.citation_id]})
    )
    sibling_router = ModelRouter(
        ModelRegistry.from_toml(CONFIG),
        {"fake": sibling_provider, "backup": sibling_provider},
    )
    sibling = BaseAgent(
        name="worker",
        description="Sibling worker",
        model_role="worker",
        model_router=sibling_router,
        system_instruction="Only retrieve evidence assigned to this worker.",
        allowed_tools=frozenset({"research.fetch_evidence"}),
        tool_executor=executor,
    )
    with pytest.raises(httpx.HTTPStatusError) as denied:
        await sibling.run(
            Task(
                "Research a separate subtask",
                {},
                task_id="sibling-task",
                parent_task_id="root-task",
                allowed_tools=frozenset({"research.fetch_evidence"}),
            )
        )
    assert denied.value.response.status_code == 404

    # Reopening the database retains both the evidence and its task associations.
    reopened = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    assert reopened.get_for_task("worker-task", source.citation_id).content == source.content
    assert reopened.get_for_task("root-task", source.citation_id).content == source.content
    with pytest.raises(KeyError):
        reopened.get_for_task("sibling-task", source.citation_id)

    await remote.aclose()
    await http_client.aclose()
