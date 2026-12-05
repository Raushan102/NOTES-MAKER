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
