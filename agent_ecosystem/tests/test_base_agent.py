from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_ecosystem.agents import AgentRegistry
from agent_ecosystem.base_agent import BaseAgent
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.tasks import Task
from agent_ecosystem.tools import ToolExecutor
from agent_ecosystem.policy import ToolDefinition
from agent_ecosystem.testing import FakeProvider

CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


@pytest.mark.asyncio
async def test_base_agent_uses_router_and_reports_selected_configured_model():
    registry = ModelRegistry.from_toml(CONFIG)
    provider = FakeProvider("agent answer")
    router = ModelRouter(registry, {"fake": provider, "backup": provider})
    agent = BaseAgent(
        name="explainer",
        description="Explains a concept",
        model_role="worker",
        model_router=router,
        system_instruction="Explain clearly.",
    )
    agents = AgentRegistry()
    agents.register(agent.as_role())

    result = await agents.get("explainer").handler(Task("Explain recursion", {"level": "beginner"}))

    assert result["content"] == "agent answer"
    assert result["model_key"] == "demo_reasoning"
    assert provider.calls[0][0] == registry.models["demo_reasoning"].model_id


@pytest.mark.asyncio
async def test_base_agent_passes_output_schema_to_model_request():
    registry = ModelRegistry.from_toml(CONFIG)
    provider = FakeProvider("{\"approved\": true, \"issues\": []}")
    router = ModelRouter(registry, {"fake": provider, "backup": provider})
    schema = {
        "type": "object",
        "properties": {"approved": {"type": "boolean"}},
        "required": ["approved"],
    }
    agent = BaseAgent(
        name="verifier",
        description="Checks a result",
        model_role="worker",
        model_router=router,
        system_instruction="Review the result.",
        output_schema=schema,
    )

    await agent.run(Task("Review this result", {}))

    assert provider.calls[0][1].output_schema == schema


@pytest.mark.asyncio
async def test_tool_enabled_master_uses_structured_output_for_its_final_answer():
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }

    class QueueRouter:
        def __init__(self):
            self.requests = []
            self.responses = [
                '{"type":"tool_call","tool":"research.search","arguments":{"query":"DDA"}}',
                '{"type":"final","content":"draft lesson"}',
                '{"answer":"structured lesson"}',
            ]

        async def generate(self, request):
            self.requests.append(request)
            return SimpleNamespace(
                content=self.responses.pop(0),
                provider="test",
                model_id="test-model",
                metadata={},
            )

    executor = ToolExecutor()
    executor.register(
        ToolDefinition(
            name="research.search",
            description="Search trusted reference sources",
            risk="low",
        ),
        lambda _arguments: {"source": "verified"},
    )
    router = QueueRouter()
    agent = BaseAgent(
        name="master",
        description="Synthesize",
        model_role="master",
        model_router=router,
        system_instruction="Synthesize the task.",
        allowed_tools=frozenset({"research.search"}),
        tool_executor=executor,
        output_schema=schema,
    )
    task = Task(
        "Write a lesson",
        {"topic": "DDA"},
        allowed_tools=frozenset({"research.search"}),
    )

    result = await agent.run(task)

    assert len(router.requests) == 3
    assert router.requests[0].output_schema is None
    assert router.requests[1].output_schema is None
    assert router.requests[2].output_schema == schema
    assert "draft lesson" in router.requests[2].messages[-1]["content"]
    assert result["content"] == '{"answer":"structured lesson"}'
    assert result["tool_calls"] == 1
