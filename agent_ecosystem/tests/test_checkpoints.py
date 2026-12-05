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
