import json

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.orchestrator import MasterOrchestrator
from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask
from agent_ecosystem.recovery import FailureReport
from agent_ecosystem.runtime import AgentRuntime, MASTER_OUTPUT_SCHEMA
from agent_ecosystem.tasks import Task, TaskStatus


class OneWorkerPlanner:
    async def plan(self, task):
        return ExecutionPlan(
            summary="One worker",
            subtasks=(PlannedSubtask(
                role="worker", goal="Prepare evidence",
                input={"topic": task.input["topic"]},
                required_capabilities=frozenset({"text"}),
            ),),
        )


@pytest.mark.asyncio
async def test_runtime_verifier_rejects_then_master_revises_before_approval():
    agents = AgentRegistry()
    master_calls = 0
    verifier_calls = 0

    async def worker(_task):
        return {"evidence": "verified source"}

    async def master(task):
        nonlocal master_calls
        master_calls += 1
        quality = 2 if task.input["review_feedback"] else 1
        return {"content": json.dumps({"quality": quality, "sections": ["lesson"]})}

    async def verifier(task):
        nonlocal verifier_calls
        verifier_calls += 1
        approved = task.input["proposed_content"]["quality"] == 2
        return {"content": json.dumps({
            "approved": approved,
            "issues": [] if approved else ["Add the missing explanation"],
        })}

    for name, handler in (
        ("worker", worker), ("master", master), ("verifier", verifier)
    ):
        agents.register(AgentRole(
            name=name, description=name, capabilities=frozenset({"text"}),
            allowed_tools=frozenset(), handler=handler,
        ))

    runtime = AgentRuntime(
        planner=OneWorkerPlanner(),
        orchestrator=MasterOrchestrator(agents),
        agents=agents,
        verifier_role="verifier",
        max_verification_rounds=1,
    )
    task = Task(goal="Generate a lesson", input={"topic": "Raster graphics"})
    result = await runtime.run(task)

    assert result["content"]["quality"] == 2
    assert result["synthesis_metadata"]["verification"]["approved"] is True
    assert result["synthesis_metadata"]["verification_rounds"] == 2
    assert master_calls == 2
    assert verifier_calls == 2
    assert task.status == TaskStatus.COMPLETED


@pytest.mark.asyncio
async def test_runtime_fails_if_verifier_rejects_after_revision_budget():
    agents = AgentRegistry()
    async def worker(_task):
        return {"evidence": "source"}
    async def master(_task):
        return {"content": json.dumps({"answer": "unverified"})}
    async def verifier(_task):
        return {"content": json.dumps({
            "approved": False, "issues": ["Missing evidence"]
        })}

    for name, handler in (
        ("worker", worker), ("master", master), ("verifier", verifier)
    ):
        agents.register(AgentRole(
            name=name, description=name, capabilities=frozenset({"text"}),
            allowed_tools=frozenset(), handler=handler,
        ))

    runtime = AgentRuntime(
        planner=OneWorkerPlanner(),
        orchestrator=MasterOrchestrator(agents),
        agents=agents,
        verifier_role="verifier",
        max_verification_rounds=0,
    )
    task = Task(goal="Generate", input={"topic": "Test"})
    result = await runtime.run(task)

    assert isinstance(result, FailureReport)
    assert task.status == TaskStatus.FAILED


def test_runtime_parser_accepts_fenced_and_prefaced_json_objects():
    assert AgentRuntime._parse_json_object(
        'The result is below:\n\x60\x60\x60json\n{"approved": true, "issues": []}\n\x60\x60\x60'
    ) == {"approved": True, "issues": []}
    assert AgentRuntime._parse_json_object(
        'Final answer: {"content": {"title": "DDA"}}\nSource: example'
    ) == {"content": {"title": "DDA"}}


def test_master_structured_envelope_is_unwrapped_to_task_content():
    raw = {
        "content": json.dumps({
            "content": {"notes": {"title": "DDA"}, "questions": {"questions": []}}
        }),
        "provider": "test",
    }
    content, metadata = AgentRuntime._extract_content(raw)
    assert content == {"notes": {"title": "DDA"}, "questions": {"questions": []}}
    assert metadata == {"provider": "test"}
    assert MASTER_OUTPUT_SCHEMA["required"] == ["content"]
    assert MASTER_OUTPUT_SCHEMA["additionalProperties"] is False
