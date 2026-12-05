import pytest

from agent_ecosystem.agents import AgentRegistry, AgentRole
from agent_ecosystem.checkpoints import (
    CheckpointSerializationError, SQLiteCheckpointStore, UnsafeResumeError,
)
from agent_ecosystem.orchestrator import MasterOrchestrator, WorkerAssignment
from agent_ecosystem.tasks import Task, TaskStatus


def test_sqlite_checkpoint_round_trip_and_revision(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "runtime" / "tasks.sqlite3")
    task = Task(
        goal="collect source summaries",
        input={"topic": "graphics", "page": 2},
        required_capabilities=frozenset({"text", "research"}),
        allowed_tools=frozenset({"research.search"}),
        retry_safe=True,
    )

    first = store.save(task)
    task.status = TaskStatus.RUNNING
    task.output = {"partial": ["source-a"]}
    second = store.save(task)
    restored = store.load(task.task_id)

    assert first.revision == 1
    assert second.revision == 2
    assert restored is not None
    assert restored.goal == task.goal
    assert restored.input == task.input
    assert restored.required_capabilities == ("research", "text")
    assert restored.allowed_tools == ("research.search",)
    assert restored.retry_safe is True
    assert restored.status == TaskStatus.RUNNING
    assert restored.output == {"partial": ["source-a"]}


def test_checkpoint_lists_only_nonterminal_tasks(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    running = Task("running", {})
    completed = Task("completed", {}, status=TaskStatus.COMPLETED)
    failed = Task("failed", {}, status=TaskStatus.FAILED)
    store.save(running)
    store.save(completed)
    store.save(failed)

    pending = store.list_incomplete()

    assert [item.task_id for item in pending] == [running.task_id]


def test_invalid_output_does_not_overwrite_existing_checkpoint(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    task = Task("serializable", {})
    original = store.save(task)
    task.output = object()

    with pytest.raises(CheckpointSerializationError):
        store.save(task)

    restored = store.load(task.task_id)
    assert restored is not None
    assert restored.revision == original.revision
    assert restored.output is None


@pytest.mark.asyncio
async def test_orchestrator_persists_worker_running_and_completed_states(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()

    async def worker(task):
        return {"done": task.goal}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))
    task = Task("persist this result", {})
    orchestrator = MasterOrchestrator(agents, checkpoint_store=store)

    result = await orchestrator.execute([WorkerAssignment("worker", task)])

    checkpoint = store.load(task.task_id)
    assert result == [{"done": "persist this result"}]
    assert checkpoint is not None
    assert checkpoint.status == TaskStatus.COMPLETED
    assert checkpoint.output == {"done": "persist this result"}


@pytest.mark.asyncio
async def test_orchestrator_persists_failed_worker_diagnostics(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()

    async def worker(task):
        raise TimeoutError("worker timed out")

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))
    task = Task("persist failure", {})
    report = await MasterOrchestrator(agents, checkpoint_store=store).execute(
        [WorkerAssignment("worker", task)]
    )

    checkpoint = store.load(task.task_id)
    assert checkpoint is not None
    assert checkpoint.status == TaskStatus.FAILED
    assert checkpoint.errors[0]["kind"] == "timeout"
    assert report.attempts[0].kind.value == "timeout"


def test_restore_running_retry_safe_task_after_restart(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    task = Task("resume safe work", {}, retry_safe=True, status=TaskStatus.RUNNING)
    task.output = {"partial_result": "saved"}
    store.save(task)

    restored = store.restore_task(task.task_id)

    assert restored.task_id == task.task_id
    assert restored.status == TaskStatus.QUEUED
    assert restored.retry_safe is True
    assert restored.output == {"partial_result": "saved"}


def test_restore_running_task_requires_retry_safe_declaration(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    task = Task("possibly side-effecting task", {}, status=TaskStatus.RUNNING)
    store.save(task)

    with pytest.raises(UnsafeResumeError):
        store.restore_task(task.task_id)


def test_restore_rejects_terminal_task(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    task = Task("already completed", {}, status=TaskStatus.COMPLETED)
    store.save(task)

    with pytest.raises(ValueError, match="terminal"):
        store.restore_task(task.task_id)


@pytest.mark.asyncio
async def test_parent_and_all_planned_children_are_checkpointed(tmp_path):
    from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask

    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()

    async def worker(task):
        return {"completed": task.goal}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))

    class FixedPlanner:
        async def plan(self, task):
            return ExecutionPlan(
                summary="one child",
                subtasks=(PlannedSubtask("worker", "child work", {"value": 1}, frozenset({"text"})),),
            )

    root = Task("parent work", {})
    result = await MasterOrchestrator(agents, checkpoint_store=store).execute_task(
        root, FixedPlanner()
    )

    parent_checkpoint = store.load(root.task_id)
    assert result == [{"completed": "child work"}]
    assert parent_checkpoint is not None
    child_id = parent_checkpoint.output["subtask_ids"][0]
    child_checkpoint = store.load(child_id)
    assert child_checkpoint is not None
    assert child_checkpoint.parent_task_id == root.task_id
    assert child_checkpoint.status == TaskStatus.COMPLETED


@pytest.mark.asyncio
async def test_resume_parent_reuses_completed_children_and_runs_only_pending_children(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()
    calls = []

    async def worker(task):
        calls.append(task.task_id)
        return {"value": task.input["value"]}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))
    parent = Task("parent task", {}, status=TaskStatus.RUNNING)
    completed = Task(
        "first child", {"value": "already done"}, parent_task_id=parent.task_id,
        assigned_role="worker", status=TaskStatus.COMPLETED, retry_safe=True,
        output={"value": "already done"},
    )
    pending = Task(
        "second child", {"value": "new work"}, parent_task_id=parent.task_id,
        assigned_role="worker", status=TaskStatus.QUEUED, retry_safe=True,
    )
    parent.output = {
        "plan_summary": "two children",
        "subtask_ids": [completed.task_id, pending.task_id],
    }
    store.save(parent)
    store.save(completed)
    store.save(pending)

    results = await MasterOrchestrator(agents, checkpoint_store=store).resume_task(parent.task_id)

    assert results == [{"value": "already done"}, {"value": "new work"}]
    assert calls == [pending.task_id]
    final_parent = store.load(parent.task_id)
    assert final_parent is not None
    assert final_parent.status == TaskStatus.COMPLETED
    assert final_parent.output["results"] == results


@pytest.mark.asyncio
async def test_resume_parent_blocks_unsafe_running_child_without_replaying_it(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()
    calls = []

    async def worker(task):
        calls.append(task.task_id)
        return {"done": True}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))
    parent = Task("parent task", {}, status=TaskStatus.RUNNING)
    child = Task(
        "possibly side-effecting child", {}, parent_task_id=parent.task_id,
        assigned_role="worker", status=TaskStatus.RUNNING, retry_safe=False,
    )
    parent.output = {"plan_summary": "one child", "subtask_ids": [child.task_id]}
    store.save(parent)
    store.save(child)

    report = await MasterOrchestrator(agents, checkpoint_store=store).resume_task(parent.task_id)

    assert report.summary == f"Child task {child.task_id} cannot be safely restored"
    assert calls == []


def test_parent_resume_lease_is_exclusive_and_owner_scoped(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    first = store.acquire_resume_lease("parent-1", lease_seconds=60)

    assert first is not None
    assert store.acquire_resume_lease("parent-1", lease_seconds=60) is None
    assert store.release_resume_lease("parent-1", "not-the-owner") is False
    assert store.acquire_resume_lease("parent-1", lease_seconds=60) is None
    assert store.release_resume_lease("parent-1", first) is True
    assert store.acquire_resume_lease("parent-1", lease_seconds=60) is not None


@pytest.mark.asyncio
async def test_resume_parent_returns_report_when_another_runtime_holds_lease(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    parent = Task("parent task", {}, status=TaskStatus.RUNNING)
    parent.output = {"plan_summary": "one child", "subtask_ids": ["child-1"]}
    store.save(parent)
    token = store.acquire_resume_lease(parent.task_id)

    orchestrator = MasterOrchestrator(AgentRegistry(), checkpoint_store=store)
    report = await orchestrator.resume_task(parent.task_id)

    assert report.summary == "Parent task is already being resumed by another runtime"
    assert store.release_resume_lease(parent.task_id, token) is True


def test_resume_lease_renewal_is_owner_scoped_and_extends_expiry(tmp_path, monkeypatch):
    import agent_ecosystem.checkpoints as checkpoints

    clock = [1000.0]
    monkeypatch.setattr(checkpoints.time, "time", lambda: clock[0])
    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    token = store.acquire_resume_lease("parent-renew", lease_seconds=5)

    assert token is not None
    clock[0] = 1004.0
    assert store.renew_resume_lease("parent-renew", "wrong-token", lease_seconds=5) is False
    assert store.renew_resume_lease("parent-renew", token, lease_seconds=5) is True
    clock[0] = 1008.0
    assert store.acquire_resume_lease("parent-renew", lease_seconds=5) is None
    assert store.release_resume_lease("parent-renew", token) is True


@pytest.mark.asyncio
async def test_resume_heartbeat_keeps_long_running_lease_alive(tmp_path):
    import asyncio

    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()
    calls = []

    async def worker(task):
        calls.append(task.task_id)
        await asyncio.sleep(1.25)
        return {"ok": True}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))
    parent = Task("parent task", {}, status=TaskStatus.RUNNING)
    child = Task(
        "long child", {}, parent_task_id=parent.task_id, assigned_role="worker",
        retry_safe=True, status=TaskStatus.QUEUED,
    )
    parent.output = {"plan_summary": "one child", "subtask_ids": [child.task_id]}
    store.save(parent)
    store.save(child)
    orchestrator = MasterOrchestrator(
        agents, checkpoint_store=store, resume_lease_seconds=1,
        resume_heartbeat_seconds=0.2,
    )

    result = await orchestrator.resume_task(parent.task_id)

    assert result == [{"ok": True}]
    assert calls == [child.task_id]
    assert store.acquire_resume_lease(parent.task_id, lease_seconds=1) is not None


@pytest.mark.asyncio
async def test_crash_after_first_child_completion_resumes_only_interrupted_retry_safe_child(tmp_path):
    import asyncio
    from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask

    store = SQLiteCheckpointStore(tmp_path / "tasks.sqlite3")
    agents = AgentRegistry()
    calls = []
    second_started = asyncio.Event()

    async def worker(task):
        calls.append(task.goal)
        if task.goal == "second child" and calls.count("second child") == 1:
            second_started.set()
            await asyncio.Event().wait()
        return {"done": task.goal}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))

    class TwoChildPlanner:
        async def plan(self, task):
            return ExecutionPlan(
                summary="two child crash-recovery plan",
                subtasks=(
                    PlannedSubtask("worker", "first child", {}, frozenset({"text"}), retry_safe=True),
                    PlannedSubtask("worker", "second child", {}, frozenset({"text"}), retry_safe=True),
                ),
            )

    root = Task("parent task", {})
    orchestrator = MasterOrchestrator(
        agents, max_workers=1, checkpoint_store=store,
        resume_lease_seconds=2, resume_heartbeat_seconds=0.25,
    )
    running = asyncio.create_task(orchestrator.execute_task(root, TwoChildPlanner()))
    await asyncio.wait_for(second_started.wait(), timeout=2)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    parent_checkpoint = store.load(root.task_id)
    assert parent_checkpoint is not None
    first_id, second_id = parent_checkpoint.output["subtask_ids"]
    first_checkpoint = store.load(first_id)
    second_checkpoint = store.load(second_id)
    assert first_checkpoint is not None and first_checkpoint.status == TaskStatus.COMPLETED
    assert second_checkpoint is not None and second_checkpoint.status == TaskStatus.RUNNING

    resumed = await orchestrator.resume_task(root.task_id)

    assert resumed == [{"done": "first child"}, {"done": "second child"}]
    assert calls == ["first child", "second child", "second child"]
    assert store.load(root.task_id).status == TaskStatus.COMPLETED
