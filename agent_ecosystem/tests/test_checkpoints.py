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
