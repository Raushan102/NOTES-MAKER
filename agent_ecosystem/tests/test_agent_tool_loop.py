import json
from pathlib import Path

import pytest

from agent_ecosystem.base_agent import BaseAgent
from agent_ecosystem.models import ModelRegistry, ModelResponse, ModelRouter
from agent_ecosystem.policy import PolicyDenied, ToolDefinition
from agent_ecosystem.tasks import Task
from agent_ecosystem.tools import ToolExecutor


CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


class SequenceProvider:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    async def generate(self, model_id, request):
        self.calls.append(request)
        value = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        return ModelResponse(
            content=value, provider="fake", model_id=model_id,
            metadata={"model_key": "demo_reasoning"},
        )


@pytest.mark.asyncio
async def test_agent_executes_only_granted_tool_then_returns_final_answer():
    provider = SequenceProvider(
        json.dumps({
            "type": "tool_call",
            "tool": "research.lookup",
            "arguments": {"query": "photosynthesis"},
        }),
        json.dumps({"type": "final", "content": "Plants convert light into chemical energy."}),
    )
    router = ModelRouter(ModelRegistry.from_toml(CONFIG), {
        "fake": provider, "backup": provider,
    })
    executor = ToolExecutor()
    calls = []

    async def lookup(args):
        calls.append(args)
        return {"summary": "Photosynthesis converts light energy into chemical energy."}

    executor.register(
        ToolDefinition("research.lookup", "Look up approved public research sources"),
        lookup,
    )
    agent = BaseAgent(
        name="researcher",
        description="Research worker",
        model_role="worker",
        model_router=router,
        system_instruction="Research accurately.",
        allowed_tools=frozenset({"research.lookup"}),
        tool_executor=executor,
    )
    result = await agent.run(Task(
        "Explain photosynthesis",
        {},
        allowed_tools=frozenset({"research.lookup"}),
    ))

    assert result["content"] == "Plants convert light into chemical energy."
    assert result["tool_calls"] == 1
    assert calls == [{"query": "photosynthesis"}]
    assert "Photosynthesis converts" in provider.calls[1].messages[-1]["content"]


@pytest.mark.asyncio
async def test_agent_rejects_tool_call_without_task_level_grant():
    provider = SequenceProvider(json.dumps({
        "type": "tool_call",
        "tool": "research.lookup",
        "arguments": {"query": "x"},
    }))
    router = ModelRouter(ModelRegistry.from_toml(CONFIG), {
        "fake": provider, "backup": provider,
    })
    executor = ToolExecutor()
    executor.register(ToolDefinition("research.lookup", "Lookup"), lambda _: "result")
    agent = BaseAgent(
        name="worker",
        description="worker",
        model_role="worker",
        model_router=router,
        system_instruction="Work",
        allowed_tools=frozenset({"research.lookup"}),
        tool_executor=executor,
    )

    with pytest.raises(PermissionError, match="ungranted"):
        await agent.run(Task("Do research", {}, allowed_tools=frozenset()))


@pytest.mark.asyncio
async def test_agent_enforces_maximum_tool_calls():
    provider = SequenceProvider(*[
        json.dumps({
            "type": "tool_call",
            "tool": "research.lookup",
            "arguments": {"query": "x"},
        })
        for _ in range(3)
    ])
    router = ModelRouter(ModelRegistry.from_toml(CONFIG), {
        "fake": provider, "backup": provider,
    })
    executor = ToolExecutor()
    executor.register(ToolDefinition("research.lookup", "Lookup"), lambda _: "result")
    agent = BaseAgent(
        name="worker",
        description="worker",
        model_role="worker",
        model_router=router,
        system_instruction="Work",
        allowed_tools=frozenset({"research.lookup"}),
        tool_executor=executor,
        max_tool_calls=1,
    )

    with pytest.raises(RuntimeError, match="tool-call limit"):
        await agent.run(Task(
            "Do research", {}, allowed_tools=frozenset({"research.lookup"}),
        ))
