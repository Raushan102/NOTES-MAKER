import pytest

from agent_ecosystem.langgraph_adapter import initial_graph_state
from agent_ecosystem.tasks import Task, TaskStatus


def test_initial_langgraph_state_is_json_compatible_and_preserves_task_contract():
    task = Task(
        goal="research and summarize",
        input={"subject": "computer graphics"},
        retry_safe=True,
        status=TaskStatus.QUEUED,
    )

    state = initial_graph_state(task)

    assert state["task"]["goal"] == task.goal
    assert state["task"]["input"] == task.input
    assert state["task"]["retry_safe"] is True
    assert state["task"]["status"] == TaskStatus.QUEUED.value
    assert state["failure"] is None
    assert state["result"] is None


def test_initial_langgraph_state_rejects_non_json_task_artifacts():
    task = Task("invalid artifact", {})
    task.output = object()

    with pytest.raises(ValueError, match="JSON serializable"):
        initial_graph_state(task)


def test_langgraph_adapter_reports_optional_dependency_when_missing(monkeypatch):
    import builtins
    from agent_ecosystem.langgraph_adapter import build_langgraph_app

    original_import = builtins.__import__

    def without_langgraph(name, *args, **kwargs):
        if name.startswith("langgraph"):
            raise ImportError("not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_langgraph)

    with pytest.raises(RuntimeError, match="optional"):
        build_langgraph_app(None, None)


@pytest.mark.asyncio
async def test_langgraph_workflow_has_separate_plan_dispatch_verify_and_recover_nodes(monkeypatch, tmp_path):
    import sys
    import types

    from agent_ecosystem.agents import AgentRegistry, AgentRole
    from agent_ecosystem.langgraph_adapter import build_langgraph_app
    from agent_ecosystem.checkpoints import SQLiteCheckpointStore
    from agent_ecosystem.orchestrator import MasterOrchestrator
    from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask

    class FakeStateGraph:
        def __init__(self, _state_type):
            self.nodes = {}
            self.edges = []
            self.conditional_edges = {}

        def add_node(self, name, function):
            self.nodes[name] = function

        def add_edge(self, source, target):
            self.edges.append((source, target))

        def add_conditional_edges(self, source, condition, mapping):
            self.conditional_edges[source] = (condition, mapping)

        def compile(self, checkpointer=None, interrupt_before=None):
            self.checkpointer = checkpointer
            self.interrupt_before = interrupt_before
            return self

    fake_graph_module = types.ModuleType("langgraph.graph")
    fake_graph_module.END = "__end__"
    fake_graph_module.START = "__start__"
    fake_graph_module.StateGraph = FakeStateGraph
    fake_langgraph = types.ModuleType("langgraph")
    fake_langgraph.graph = fake_graph_module
    monkeypatch.setitem(sys.modules, "langgraph", fake_langgraph)
    monkeypatch.setitem(sys.modules, "langgraph.graph", fake_graph_module)

    agents = AgentRegistry()

    async def worker(task):
        return {"answer": task.input["value"]}

    agents.register(AgentRole(
        "worker", "trusted worker", frozenset({"text"}), frozenset(), worker
    ))

    class Planner:
        async def plan(self, _task):
            return ExecutionPlan("one task", (
                PlannedSubtask("worker", "do the work", {"value": 42}, frozenset({"text"})),
            ))

    graph = build_langgraph_app(
        MasterOrchestrator(agents, checkpoint_store=SQLiteCheckpointStore(tmp_path / 'graph.sqlite3')),
        Planner(),
    )
    assert set(graph.nodes) == {"plan", "dispatch", "verify", "recover"}

    state = initial_graph_state(Task("test graph", {}))
    planned = await graph.nodes["plan"](state)
    assert len(planned["assignments"]) == 1
    dispatched = await graph.nodes["dispatch"](planned)
    assert dispatched["failure"] is None
    verified = await graph.nodes["verify"](dispatched)
    assert verified["verified"] is True
    assert verified["task"]["status"] == TaskStatus.COMPLETED.value
    assert verified["task"]["output"]["results"] == [{"answer": 42}]


@pytest.mark.asyncio
async def test_real_langgraph_checkpointer_resumes_from_interrupted_dispatch(tmp_path):
    pytest.importorskip("langgraph")
    from langgraph.checkpoint.memory import InMemorySaver
    from agent_ecosystem.agents import AgentRegistry, AgentRole
    from agent_ecosystem.checkpoints import SQLiteCheckpointStore
    from agent_ecosystem.langgraph_adapter import build_langgraph_app, initial_graph_state
    from agent_ecosystem.orchestrator import MasterOrchestrator
    from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask

    agents = AgentRegistry()
    calls = []

    async def worker(task):
        calls.append(task.goal)
        return {"done": task.goal}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))

    class Planner:
        async def plan(self, _task):
            return ExecutionPlan("one child", (
                PlannedSubtask("worker", "checkpointed child", {}, frozenset({"text"})),
            ))

    checkpointer = InMemorySaver()
    graph = build_langgraph_app(
        MasterOrchestrator(
            agents,
            checkpoint_store=SQLiteCheckpointStore(tmp_path / "runtime.sqlite3"),
        ),
        Planner(),
        checkpointer=checkpointer,
        interrupt_before=["dispatch"],
    )
    config = {"configurable": {"thread_id": "graph-resume-thread"}}
    paused = await graph.ainvoke(
        initial_graph_state(Task("graph resume task", {}, retry_safe=True)),
        config=config,
    )
    assert paused["verified"] is False
    assert calls == []

    resumed = await graph.ainvoke(None, config=config)

    assert resumed["verified"] is True
    assert resumed["task"]["status"] == TaskStatus.COMPLETED.value
    assert calls == ["checkpointed child"]


@pytest.mark.asyncio
async def test_real_langgraph_resume_recovers_after_dispatch_node_interruption(tmp_path):
    import asyncio

    pytest.importorskip("langgraph")
    from langgraph.checkpoint.memory import InMemorySaver
    from agent_ecosystem.agents import AgentRegistry, AgentRole
    from agent_ecosystem.checkpoints import SQLiteCheckpointStore
    from agent_ecosystem.langgraph_adapter import build_langgraph_app, initial_graph_state
    from agent_ecosystem.orchestrator import MasterOrchestrator
    from agent_ecosystem.planning import ExecutionPlan, PlannedSubtask

    agents = AgentRegistry()
    calls = []
    second_child_started = asyncio.Event()

    async def worker(task):
        calls.append(task.goal)
        if task.goal == "second graph child" and calls.count("second graph child") == 1:
            second_child_started.set()
            await asyncio.Event().wait()
        return {"done": task.goal}

    agents.register(AgentRole("worker", "worker", frozenset({"text"}), frozenset(), worker))

    class Planner:
        async def plan(self, _task):
            return ExecutionPlan("two children", (
                PlannedSubtask("worker", "first graph child", {}, frozenset({"text"})),
                PlannedSubtask("worker", "second graph child", {}, frozenset({"text"})),
            ))

    graph = build_langgraph_app(
        MasterOrchestrator(
            agents, max_workers=1,
            checkpoint_store=SQLiteCheckpointStore(tmp_path / "graph-crash.sqlite3"),
        ),
        Planner(),
        checkpointer=InMemorySaver(),
    )
    config = {"configurable": {"thread_id": "graph-dispatch-crash"}}
    interrupted = asyncio.create_task(graph.ainvoke(
        initial_graph_state(Task("graph crash task", {}, retry_safe=True)),
        config=config,
    ))
    await asyncio.wait_for(second_child_started.wait(), timeout=3)
    interrupted.cancel()
    with pytest.raises(asyncio.CancelledError):
        await interrupted

    resumed = await graph.ainvoke(None, config=config)

    assert resumed["verified"] is True
    assert resumed["task"]["status"] == TaskStatus.COMPLETED.value
    assert calls == ["first graph child", "second graph child", "second graph child"]
