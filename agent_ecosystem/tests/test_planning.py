import json
from pathlib import Path

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.planning import DynamicPlanner, PlanningError
from agent_ecosystem.tasks import Task
from agent_ecosystem.testing import FakeProvider

CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


@pytest.mark.asyncio
async def test_planner_creates_dynamic_worker_assignments():
    agents = AgentRegistry()

    async def noop(task):
        return task.goal

    agents.register(AgentRole("research", "researches sources", frozenset({"text"}), frozenset(), noop))
    agents.register(AgentRole("writer", "writes explanations", frozenset({"text"}), frozenset(), noop))
    plan_json = json.dumps({
        "summary": "research then explain",
        "subtasks": [
            {"role": "research", "goal": "collect facts", "input": {"topic": "x"}, "required_capabilities": ["text"]},
            {"role": "writer", "goal": "explain facts", "input": {"topic": "x"}, "required_capabilities": ["text"]},
        ],
    })
    registry = ModelRegistry.from_toml(CONFIG)
    router = ModelRouter(registry, {"fake": FakeProvider(plan_json), "backup": FakeProvider()})
    plan = await DynamicPlanner(router, agents, max_subtasks=3).plan(Task("Explain topic", {"topic": "x"}))
    assert [item.role for item in plan.subtasks] == ["research", "writer"]
    assert router.providers["fake"].calls[0][1].output_schema["required"] == ["summary", "subtasks"]


@pytest.mark.asyncio
async def test_planner_rejects_unregistered_role():
    agents = AgentRegistry()
    registry = ModelRegistry.from_toml(CONFIG)
    response = json.dumps({"summary": "bad", "subtasks": [
        {"role": "made_up", "goal": "do something", "input": {}, "required_capabilities": ["text"]}
    ]})
    router = ModelRouter(registry, {"fake": FakeProvider(response), "backup": FakeProvider()})
    with pytest.raises(PlanningError, match="unregistered role"):
        await DynamicPlanner(router, agents).plan(Task("task", {}))


@pytest.mark.asyncio
async def test_planner_rejects_too_many_subtasks_instead_of_dropping_work():
    agents = AgentRegistry()

    async def noop(task):
        return None

    agents.register(AgentRole("worker", "generic", frozenset({"text"}), frozenset(), noop))
    response = json.dumps({"summary": "too many", "subtasks": [
        {"role": "worker", "goal": f"part {i}", "input": {}, "required_capabilities": ["text"]}
        for i in range(3)
    ]})
    registry = ModelRegistry.from_toml(CONFIG)
    router = ModelRouter(registry, {"fake": FakeProvider(response), "backup": FakeProvider()})
    with pytest.raises(PlanningError, match="limit is 2"):
        await DynamicPlanner(router, agents, max_subtasks=2).plan(Task("big task", {}))


@pytest.mark.asyncio
async def test_planner_cannot_assign_master_or_verifier_as_workers():
    agents = AgentRegistry()

    async def noop(task):
        return task.goal

    agents.register(AgentRole("worker", "ordinary worker", frozenset({"text"}), frozenset(), noop))
    agents.register(AgentRole(
        "master", "synthesis only", frozenset({"text"}), frozenset(), noop,
        dispatchable=False,
    ))
    response = json.dumps({"summary": "invalid role", "subtasks": [
        {"role": "master", "goal": "synthesize", "input": {}, "required_capabilities": ["text"]}
    ]})
    registry = ModelRegistry.from_toml(CONFIG)
    provider = FakeProvider(response)
    router = ModelRouter(registry, {"fake": provider, "backup": FakeProvider()})

    with pytest.raises(PlanningError, match="non-dispatchable"):
        await DynamicPlanner(router, agents).plan(Task("Generate notes", {}))

    prompt = json.loads(provider.calls[0][1].messages[1]["content"])
    assert [role["name"] for role in prompt["registered_roles"]] == ["worker"]
