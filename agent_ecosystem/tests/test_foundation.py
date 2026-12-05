from pathlib import Path

import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.health import ProviderHealth
from agent_ecosystem.models import (
    ModelConfigurationError, ModelRegistry, ModelRequest, ModelRouter, ModelRoutingError
)
from agent_ecosystem.orchestrator import MasterOrchestrator, WorkerAssignment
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
