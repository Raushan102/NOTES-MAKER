import asyncio
import json

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.orchestrator import MasterOrchestrator
from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask
from agent_ecosystem.recovery import FailureReport
from agent_ecosystem.runtime import AgentRuntime
from agent_ecosystem.tasks import Task, TaskStatus


class FakePlanner:
    async def plan(self, task):
        return ExecutionPlan(
            summary="Split research and explanation",
            subtasks=(
                PlannedSubtask(
                    role="worker",
                    goal="Research the topic",
                    input={"topic": task.input["topic"]},
                    required_capabilities=frozenset({"text"}),
                ),
                PlannedSubtask(
                    role="worker",
                    goal="Explain the topic",
                    input={"topic": task.input["topic"]},
                    required_capabilities=frozenset({"text"}),
                ),
            ),
        )


@pytest.mark.asyncio
async def test_runtime_dispatches_workers_then_master_merges_to_json_object():
    agents = AgentRegistry()
    async def worker(task):
        return {"finding": task.goal, "topic": task.input["topic"]}

    async def master(task):
        assert len(task.input["worker_results"]) == 2
        assert task.input["output_contract"] == {"content": "object"}
        return {"content": json.dumps({"sections": [{"title": "Merged"}]})}

    agents.register(AgentRole(
        name="worker", description="Worker", capabilities=frozenset({"text"}),
        allowed_tools=frozenset(), handler=worker,
    ))
    agents.register(AgentRole(
        name="master", description="Master synthesizer", capabilities=frozenset({"text"}),
        allowed_tools=frozenset(), handler=master,
    ))
    orchestrator = MasterOrchestrator(agents, max_workers=2)
    runtime = AgentRuntime(
        planner=FakePlanner(), orchestrator=orchestrator, agents=agents
    )
    root = Task(
        goal="Generate notes",
        input={"topic": "DDA", "output_contract": {"content": "object"}},
    )

    result = await runtime.run(root)

    assert result["content"] == {"sections": [{"title": "Merged"}]}
    assert root.status == TaskStatus.COMPLETED
    assert root.output["merged_result"] == result


@pytest.mark.asyncio
async def test_runtime_fails_closed_when_master_does_not_return_json():
    agents = AgentRegistry()
    async def worker(_task):
        return {"ok": True}

    async def master(_task):
        return {"content": "not JSON"}

    for name, handler in (("worker", worker), ("master", master)):
        agents.register(AgentRole(
            name=name, description=name, capabilities=frozenset({"text"}),
            allowed_tools=frozenset(), handler=handler,
        ))
    runtime = AgentRuntime(
        planner=FakePlanner(),
        orchestrator=MasterOrchestrator(agents),
        agents=agents,
    )
    root = Task(goal="Generate notes", input={"topic": "DDA"})
    result = await runtime.run(root)

    assert isinstance(result, FailureReport)
    assert root.status == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_cancellation_marks_root_and_worker_checkpoints_cancelled():
    agents = AgentRegistry()
    started = asyncio.Event()

    async def worker(_task):
        started.set()
        await asyncio.Event().wait()

    class MemoryCheckpointStore:
        def __init__(self):
            self.tasks = {}

        def save(self, task):
            self.tasks[task.task_id] = task

    store = MemoryCheckpointStore()
    async def master(_task):
        return {"content": "{}"}

    agents.register(AgentRole(
        name="worker", description="Worker", capabilities=frozenset({"text"}),
        allowed_tools=frozenset(), handler=worker,
    ))
    agents.register(AgentRole(
        name="master", description="Master", capabilities=frozenset({"text"}),
        allowed_tools=frozenset(), handler=master, dispatchable=False,
    ))
    orchestrator = MasterOrchestrator(agents, max_workers=2, checkpoint_store=store)
    runtime = AgentRuntime(
        planner=FakePlanner(), orchestrator=orchestrator, agents=agents
    )
    root = Task(goal="Generate notes", input={"topic": "DDA"})

    operation = asyncio.create_task(runtime.run(root))
    await asyncio.wait_for(started.wait(), timeout=2)
    operation.cancel()
    with pytest.raises(asyncio.CancelledError):
        await operation

    assert root.status == TaskStatus.CANCELLED
    child_tasks = [task for task in store.tasks.values() if task.parent_task_id == root.task_id]
    assert child_tasks
    assert all(task.status == TaskStatus.CANCELLED for task in child_tasks)
