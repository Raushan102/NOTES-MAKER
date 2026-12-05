from pathlib import Path

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.health import ProviderHealth
from agent_ecosystem.models import (
    ModelConfigurationError, ModelRegistry, ModelRequest, ModelRouter, ModelRoutingError
)
from agent_ecosystem.orchestrator import MasterOrchestrator, WorkerAssignment
from agent_ecosystem.recovery import FailureReport
from agent_ecosystem.policy import PolicyDenied, ToolDefinition, ToolRegistry
from agent_ecosystem.recovery import FailureKind, classify_failure
from agent_ecosystem.tasks import Task, TaskStatus
from agent_ecosystem.testing import FakeProvider

CONFIG = Path(__file__).parents[1] / "config" / "models.example.toml"


@pytest.mark.asyncio
async def test_model_is_selected_from_configuration_not_agent_code():
    registry = ModelRegistry.from_toml(CONFIG)
    provider = FakeProvider("selected from config")
    router = ModelRouter(registry, {"fake": provider, "backup": provider})
    result = await router.generate(ModelRequest(role="planner", messages=[{"role": "user", "content": "plan"}]))
    assert result.content == "selected from config"
    assert provider.calls[0][0] == registry.models["demo_reasoning"].model_id
    assert result.metadata["model_key"] == "demo_reasoning"


@pytest.mark.asyncio
async def test_router_rejects_missing_capability():
    registry = ModelRegistry.from_toml(CONFIG)
    router = ModelRouter(registry, {"fake": FakeProvider(), "backup": FakeProvider()})
    with pytest.raises(ModelConfigurationError):
        router.resolve(ModelRequest(role="planner", messages=[], required_capabilities=frozenset({"vision"})))


@pytest.mark.asyncio
async def test_router_uses_configured_fallback_after_provider_outage():
    registry = ModelRegistry.from_toml(CONFIG)
    primary = FakeProvider(error=RuntimeError("503 provider unavailable"))
    backup = FakeProvider("backup response")
    router = ModelRouter(registry, {"fake": primary, "backup": backup})
    result = await router.generate(ModelRequest(role="general", messages=[]))
    assert result.content == "backup response"
    assert result.provider == "backup"
    assert result.metadata["fallback_used"] is True
    assert len(primary.calls) == 1


@pytest.mark.asyncio
async def test_router_does_not_retry_same_provider_after_invalid_credentials():
    registry = ModelRegistry.from_toml(CONFIG)
    primary = FakeProvider(error=RuntimeError("401 invalid API key"))
    backup = FakeProvider("backup response")
    router = ModelRouter(registry, {"fake": primary, "backup": backup})
    result = await router.generate(ModelRequest(role="general", messages=[]))
    assert result.provider == "backup"
    assert len(primary.calls) == 1


@pytest.mark.asyncio
async def test_router_returns_attempt_history_when_all_models_fail():
    registry = ModelRegistry.from_toml(CONFIG)
    router = ModelRouter(
        registry,
        {"fake": FakeProvider(error=TimeoutError("timed out")), "backup": FakeProvider(error=TimeoutError("timed out"))},
    )
    with pytest.raises(ModelRoutingError) as caught:
        await router.generate(ModelRequest(role="general", messages=[]))
    assert len(caught.value.attempts) == 2


def test_policy_blocks_application_source_mutation_tools():
    tools = ToolRegistry()
    with pytest.raises(PolicyDenied):
        tools.register(ToolDefinition("application_source.write", "edit source"))
    with pytest.raises(PolicyDenied):
        tools.authorize("host_shell.exec", frozenset({"host_shell.exec"}), frozenset({"host_shell.exec"}))


def test_tool_requires_both_role_and_task_grants():
    tools = ToolRegistry()
    tools.register(ToolDefinition("research.search", "search the web"))
    with pytest.raises(PolicyDenied):
        tools.authorize("research.search", frozenset({"research.search"}), frozenset())


@pytest.mark.asyncio
async def test_orchestrator_runs_registered_workers_and_marks_completion():
    agents = AgentRegistry()

    async def handler(task):
        return {"answer": task.goal}

    agents.register(AgentRole("writer", "writes content", frozenset({"text"}), frozenset(), handler))
    tasks = [Task(goal="part one", input={}), Task(goal="part two", input={})]
    orchestrator = MasterOrchestrator(agents, max_workers=2)
    results = await orchestrator.execute([WorkerAssignment("writer", task) for task in tasks])
    assert results == [{"answer": "part one"}, {"answer": "part two"}]
    assert all(task.status == TaskStatus.COMPLETED for task in tasks)


@pytest.mark.asyncio
async def test_worker_failure_returns_structured_diagnostic_without_source_mutation():
    agents = AgentRegistry()

    async def broken(task):
        raise TimeoutError("worker timed out")

    agents.register(AgentRole("worker", "test", frozenset({"text"}), frozenset(), broken))
    task = Task(goal="generate", input={})
    report = await MasterOrchestrator(agents).execute([WorkerAssignment("worker", task)])
    assert report.attempts[0].kind == FailureKind.TIMEOUT
    assert report.attempts[0].recovery_action
    assert task.status == TaskStatus.FAILED


def test_failure_classifier_does_not_retry_invalid_credentials():
    error = RuntimeError("401 invalid API key")
    assert classify_failure(error) == FailureKind.INVALID_CREDENTIALS


@pytest.mark.asyncio
async def test_router_cools_down_unhealthy_provider_and_uses_backup():
    registry = ModelRegistry.from_toml(CONFIG)
    primary = FakeProvider(error=RuntimeError("503 provider unavailable"))
    backup = FakeProvider("backup response")
    health = ProviderHealth(cooldown_seconds=60, failures_before_cooldown=1)
    router = ModelRouter(registry, {"fake": primary, "backup": backup}, health=health)

    first = await router.generate(ModelRequest(role="general", messages=[]))
    second = await router.generate(ModelRequest(role="general", messages=[]))

    assert first.provider == "backup"
    assert second.provider == "backup"
    assert len(primary.calls) == 1
    assert len(backup.calls) == 2


@pytest.mark.asyncio
async def test_retry_safe_task_is_reassigned_to_compatible_worker():
    agents = AgentRegistry()
    calls = []

    async def unavailable(task):
        calls.append("primary")
        raise TimeoutError("worker timed out")

    async def replacement(task):
        calls.append("replacement")
        return {"worker": "replacement"}

    agents.register(AgentRole("primary", "primary worker", frozenset({"text"}), frozenset(), unavailable))
    agents.register(AgentRole("replacement", "backup worker", frozenset({"text"}), frozenset(), replacement))
    task = Task(goal="safe read-only work", input={}, retry_safe=True)

    result = await MasterOrchestrator(agents, max_retries=1).execute(
        [WorkerAssignment("primary", task)]
    )

    assert result == [{"worker": "replacement"}]
    assert calls == ["primary", "replacement"]
    assert task.status == TaskStatus.COMPLETED
    assert task.errors[0]["kind"] == FailureKind.TIMEOUT.value
    assert len(task.errors) == 1


@pytest.mark.asyncio
async def test_non_retry_safe_task_is_not_reexecuted_after_timeout():
    agents = AgentRegistry()
    calls = []

    async def side_effecting(task):
        calls.append("called")
        raise TimeoutError("worker timed out")

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), side_effecting))
    agents.register(AgentRole("backup", "backup", frozenset({"text"}), frozenset(), side_effecting))
    task = Task(goal="possibly side-effecting work", input={}, retry_safe=False)

    report = await MasterOrchestrator(agents, max_retries=3).execute(
        [WorkerAssignment("worker", task)]
    )

    assert isinstance(report, FailureReport)
    assert calls == ["called"]
    assert task.status == TaskStatus.FAILED
    assert len(report.attempts) == 1


@pytest.mark.asyncio
async def test_worker_reassignment_never_uses_role_without_required_tool_grant():
    agents = AgentRegistry()
    calls = []

    async def primary(task):
        calls.append("primary")
        raise TimeoutError("worker timed out")

    async def ungranted(task):
        calls.append("ungranted")
        return "should not run"

    agents.register(AgentRole("primary", "primary", frozenset({"text"}), frozenset({"research.read"}), primary))
    agents.register(AgentRole("ungranted", "no tool grant", frozenset({"text"}), frozenset(), ungranted))
    task = Task(
        goal="read sources",
        input={},
        allowed_tools=frozenset({"research.read"}),
        retry_safe=True,
    )

    report = await MasterOrchestrator(agents, max_retries=1).execute(
        [WorkerAssignment("primary", task)]
    )

    assert isinstance(report, FailureReport)
    assert calls == ["primary"]


def test_failure_intelligence_recommends_context_chunking_without_replaying_task():
    from agent_ecosystem.recovery import FailureIntelligenceEngine, RecoveryAction

    engine = FailureIntelligenceEngine()
    task = Task(goal="summarize a large document", input={"document": "..."})
    plan = engine.plan(
        task,
        RuntimeError("maximum context length exceeded"),
        available_tools=frozenset({"document.extract"}),
        supports_context_chunking=True,
    )

    assert plan.actions == (RecoveryAction.CHUNK_CONTEXT,)
    assert plan.requires_replanning is True
    assert plan.may_reexecute_original_task is False


def test_failure_intelligence_only_repairs_invalid_output_when_repairer_is_available():
    from agent_ecosystem.recovery import FailureIntelligenceEngine, RecoveryAction

    engine = FailureIntelligenceEngine()
    task = Task(goal="produce structured JSON", input={})
    plan = engine.plan(
        task,
        ValueError("invalid JSON schema validation"),
        output_repair_available=True,
    )

    assert plan.actions == (RecoveryAction.REPAIR_OUTPUT,)
    assert plan.may_reexecute_original_task is False


def test_failure_intelligence_never_retries_non_retry_safe_task():
    from agent_ecosystem.recovery import FailureIntelligenceEngine, RecoveryAction

    engine = FailureIntelligenceEngine()
    task = Task(goal="perform external action", input={}, retry_safe=False)
    plan = engine.plan(
        task,
        TimeoutError("worker timed out"),
        compatible_alternate_worker=True,
    )

    assert RecoveryAction.MANUAL_REVIEW in plan.actions
    assert RecoveryAction.REASSIGN_WORKER not in plan.actions
    assert plan.may_reexecute_original_task is False


def test_failure_intelligence_selects_approved_alternate_tool_for_tool_failure():
    from agent_ecosystem.recovery import FailureIntelligenceEngine, RecoveryAction

    engine = FailureIntelligenceEngine()
    task = Task(
        goal="retrieve a source",
        input={},
        allowed_tools=frozenset({"research.search", "research.wikipedia"}),
        retry_safe=True,
    )
    plan = engine.plan(
        task,
        RuntimeError("tool failure: search provider unavailable"),
        available_tools=frozenset({"research.wikipedia"}),
    )

    assert plan.actions == (RecoveryAction.ALTERNATE_TOOL,)
    assert plan.selected_tool == "research.wikipedia"


def test_failure_intelligence_returns_manual_review_for_unknown_failure():
    from agent_ecosystem.recovery import FailureIntelligenceEngine, RecoveryAction

    plan = FailureIntelligenceEngine().plan(
        Task(goal="unknown task", input={}),
        RuntimeError("unexpected condition"),
    )

    assert plan.actions == (RecoveryAction.MANUAL_REVIEW,)


@pytest.mark.asyncio
async def test_failure_intelligence_executes_bounded_same_worker_backoff_for_retry_safe_task():
    agents = AgentRegistry()
    calls = []

    async def flaky(task):
        calls.append("worker")
        if len(calls) < 3:
            raise TimeoutError("worker timed out")
        return {"recovered": True}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), flaky))
    task = Task(goal="safe transient operation", input={}, retry_safe=True)
    orchestrator = MasterOrchestrator(
        agents, max_retries=2, max_recovery_actions=2,
    )

    result = await orchestrator.execute([WorkerAssignment("worker", task)])

    assert result == [{"recovered": True}]
    assert calls == ["worker", "worker", "worker"]
    assert task.status == TaskStatus.COMPLETED
    assert [item["recovery_action"] for item in task.errors] == [
        "backoff_retry", "backoff_retry"
    ]
    assert all(item["recovery_budget"] == 2 for item in task.errors)


@pytest.mark.asyncio
async def test_failure_intelligence_enforces_recovery_budget():
    agents = AgentRegistry()
    calls = []

    async def always_fails(task):
        calls.append("worker")
        raise TimeoutError("worker timed out")

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), always_fails))
    task = Task(goal="safe transient operation", input={}, retry_safe=True)
    report = await MasterOrchestrator(
        agents, max_retries=5, max_recovery_actions=1,
    ).execute([WorkerAssignment("worker", task)])

    assert isinstance(report, FailureReport)
    assert calls == ["worker", "worker"]
    assert task.status == TaskStatus.FAILED
    assert task.errors[-1]["recovery_action"] == "manual_review"
    assert task.errors[-1]["recovery_budget"] == 1


@pytest.mark.asyncio
async def test_failure_intelligence_does_not_claim_unregistered_output_repair():
    agents = AgentRegistry()

    async def invalid_output(task):
        raise ValueError("invalid JSON schema validation")

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), invalid_output))
    task = Task(goal="generate JSON", input={})
    report = await MasterOrchestrator(agents).execute([WorkerAssignment("worker", task)])

    assert isinstance(report, FailureReport)
    assert task.errors[-1]["recovery_action"] == "manual_review"


@pytest.mark.asyncio
async def test_registered_output_repair_runs_and_must_pass_strict_validator():
    from agent_ecosystem.recovery import RecoveryAction
    from agent_ecosystem.recovery_handlers import RecoveryHandlerRegistry, RecoveryResult

    agents = AgentRegistry()

    async def invalid_output(task):
        raise ValueError("invalid JSON schema validation")

    agents.register(AgentRole("writer", "writer", frozenset({"text"}), frozenset(), invalid_output))
    handlers = RecoveryHandlerRegistry()
    handlers.register(
        RecoveryAction.REPAIR_OUTPUT,
        lambda context: RecoveryResult(output={"valid": True}),
        validator=lambda output: isinstance(output, dict) and output.get("valid") is True,
    )
    task = Task(goal="produce valid JSON", input={})
    result = await MasterOrchestrator(agents, recovery_handlers=handlers).execute(
        [WorkerAssignment("writer", task)]
    )

    assert result == [{"valid": True}]
    assert task.status == TaskStatus.COMPLETED
    assert task.errors[-1]["recovery_action"] == "repair_output"


@pytest.mark.asyncio
async def test_output_repair_is_rejected_when_strict_validator_fails():
    from agent_ecosystem.recovery import RecoveryAction
    from agent_ecosystem.recovery_handlers import RecoveryHandlerRegistry, RecoveryResult

    agents = AgentRegistry()

    async def invalid_output(task):
        raise ValueError("invalid JSON schema validation")

    agents.register(AgentRole("writer", "writer", frozenset({"text"}), frozenset(), invalid_output))
    handlers = RecoveryHandlerRegistry()
    handlers.register(
        RecoveryAction.REPAIR_OUTPUT,
        lambda context: RecoveryResult(output={"not_valid": True}),
        validator=lambda output: isinstance(output, dict) and output.get("valid") is True,
    )
    task = Task(goal="produce valid JSON", input={})
    report = await MasterOrchestrator(agents, recovery_handlers=handlers).execute(
        [WorkerAssignment("writer", task)]
    )

    assert isinstance(report, FailureReport)
    assert task.status == TaskStatus.FAILED
    assert task.errors[-1]["recovery_action"] == "manual_review"


@pytest.mark.asyncio
async def test_alternate_tool_recovery_uses_only_dual_granted_registered_tool():
    from agent_ecosystem.recovery_handlers import RecoveryContext, RecoveryHandlerRegistry

    agents = AgentRegistry()

    async def broken_search(task):
        raise RuntimeError("tool failure: search provider unavailable")

    agents.register(AgentRole(
        "researcher", "researcher", frozenset({"text"}),
        frozenset({"research.search", "research.wikipedia"}), broken_search
    ))
    handlers = RecoveryHandlerRegistry()
    handlers.register_alternate_tool(
        "research.wikipedia",
        lambda context: {"source": "wikipedia", "goal": context.task.goal},
    )
    task = Task(
        goal="retrieve a source", input={},
        allowed_tools=frozenset({"research.search", "research.wikipedia"}),
    )
    result = await MasterOrchestrator(agents, recovery_handlers=handlers).execute(
        [WorkerAssignment("researcher", task)]
    )

    assert result == [{"source": "wikipedia", "goal": "retrieve a source"}]
    assert task.status == TaskStatus.COMPLETED
    assert task.errors[-1]["selected_alternate_tool"] == "research.wikipedia"


@pytest.mark.asyncio
async def test_chunk_handler_dispatches_only_validated_child_assignments():
    from agent_ecosystem.recovery import RecoveryAction
    from agent_ecosystem.recovery_handlers import RecoveryHandlerRegistry, RecoveryResult

    agents = AgentRegistry()

    async def oversized(task):
        raise RuntimeError("maximum context length exceeded")

    async def chunk_worker(task):
        return {"part": task.input["part"]}

    agents.register(AgentRole("reader", "reader", frozenset({"text"}), frozenset(), oversized))
    agents.register(AgentRole("chunk_reader", "chunk reader", frozenset({"text"}), frozenset(), chunk_worker))
    handlers = RecoveryHandlerRegistry()

    def split(context):
        return RecoveryResult(assignments=[
            WorkerAssignment("chunk_reader", Task(
                goal="process first chunk", input={"part": 1},
                parent_task_id=context.task.task_id,
                allowed_tools=context.task.allowed_tools,
                retry_safe=context.task.retry_safe,
            )),
            WorkerAssignment("chunk_reader", Task(
                goal="process second chunk", input={"part": 2},
                parent_task_id=context.task.task_id,
                allowed_tools=context.task.allowed_tools,
                retry_safe=context.task.retry_safe,
            )),
        ])

    handlers.register(RecoveryAction.CHUNK_CONTEXT, split)
    task = Task(goal="process large document", input={"document": "large"})
    result = await MasterOrchestrator(agents, recovery_handlers=handlers).execute(
        [WorkerAssignment("reader", task)]
    )

    assert result == [[{"part": 1}, {"part": 2}]]
    assert task.status == TaskStatus.COMPLETED

@pytest.mark.asyncio
async def test_model_router_recovery_uses_configured_untried_fallback():
    from agent_ecosystem.models import ModelRequest, ModelRoutingError
    from agent_ecosystem.recovery import FailureIntelligenceEngine, FailureKind, RecoveryAction, classify_failure
    from agent_ecosystem.recovery_handlers import RecoveryContext, RecoveryHandlerRegistry
    from agent_ecosystem.router_recovery import register_model_router_fallback

    registry = ModelRegistry.from_toml(CONFIG)
    primary = FakeProvider(error=RuntimeError("503 provider unavailable"))
    backup = FakeProvider("fallback response")
    router = ModelRouter(registry, {"fake": primary, "backup": backup})
    request = ModelRequest(role="general", messages=[{"role": "user", "content": "hello"}])

    # Simulate the exhausted primary route with provider-level diagnostics.
    error = ModelRoutingError("general", [{
        "provider": "fake", "model": "primary-model",
        "failure_kind": "provider_unavailable", "message": "unavailable"
    }])
    assert classify_failure(error) == FailureKind.PROVIDER_UNAVAILABLE

    handlers = RecoveryHandlerRegistry()
    register_model_router_fallback(handlers, router, lambda context: request)
    task = Task(goal="generate a response", input={}, retry_safe=False)
    plan = FailureIntelligenceEngine().plan(
        task, error, model_fallback_available=handlers.has(RecoveryAction.ROUTE_FALLBACK)
    )
    assert plan.actions == (RecoveryAction.ROUTE_FALLBACK,)

    context = RecoveryContext(task, "writer", error, plan)
    response = await handlers.invoke(RecoveryAction.ROUTE_FALLBACK, context)
    assert response.content == "fallback response"
    assert response.provider == "backup"
    assert len(primary.calls) == 0  # The failed provider is not replayed.
    assert len(backup.calls) == 1
