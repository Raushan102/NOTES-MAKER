import json
from pathlib import Path

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.orchestrator import MasterOrchestrator
from agent_ecosystem.planning import DynamicPlanner
from agent_ecosystem.tasks import Task, TaskStatus
from agent_ecosystem.testing import FakeProvider

CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


@pytest.mark.asyncio
async def test_master_orchestrator_understands_plan_and_dispatches_workers():
    agents = AgentRegistry()
    completed = []

    async def worker(task):
        completed.append(task.goal)
        return {"completed": task.goal}

    agents.register(AgentRole("research", "researches", frozenset({"text"}), frozenset(), worker))
    agents.register(AgentRole("writer", "writes", frozenset({"text"}), frozenset(), worker))
    plan = json.dumps({"summary": "two-part task", "subtasks": [
        {"role": "research", "goal": "research the topic", "input": {"topic": "x"}, "required_capabilities": ["text"]},
        {"role": "writer", "goal": "write the explanation", "input": {"topic": "x"}, "required_capabilities": ["text"]},
    ]})
    registry = ModelRegistry.from_toml(CONFIG)
    router = ModelRouter(registry, {"fake": FakeProvider(plan), "backup": FakeProvider()})
    planner = DynamicPlanner(router, agents, max_subtasks=4)
    root = Task("Explain a topic", {"topic": "x"})

    result = await MasterOrchestrator(agents, max_workers=2).execute_task(root, planner)

    assert isinstance(result, list), result.to_dict() if hasattr(result, 'to_dict') else result
    assert len(result) == 2
    assert set(completed) == {"research the topic", "write the explanation"}
    assert root.status == TaskStatus.COMPLETED
    assert root.output["plan_summary"] == "two-part task"
