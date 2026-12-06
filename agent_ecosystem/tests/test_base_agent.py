from pathlib import Path

import pytest

from agent_ecosystem.agents import AgentRegistry
from agent_ecosystem.base_agent import BaseAgent
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.tasks import Task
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
