"""Optional LangGraph entry point for the trusted Master Orchestrator.

The core package remains usable without LangGraph. The adapter deliberately
passes JSON-compatible state through LangGraph; worker code and permissions
remain owned by the registered-agent runtime.
"""
from __future__ import annotations

import json
from typing import Any, TypedDict

from .orchestrator import MasterOrchestrator
from .planning import DynamicPlanner
from .recovery import FailureReport
from .tasks import Task, TaskStatus


class OrchestrationState(TypedDict, total=False):
    task: dict[str, Any]
    result: Any
    failure: dict[str, Any] | None


def _task_from_payload(payload: dict[str, Any]) -> Task:
    return Task(
        goal=payload["goal"],
        input=payload["input"],
        task_id=payload["task_id"],
        parent_task_id=payload.get("parent_task_id"),
        required_capabilities=frozenset(payload.get("required_capabilities", ["text"])),
        allowed_tools=frozenset(payload.get("allowed_tools", [])),
        retry_safe=bool(payload.get("retry_safe", False)),
        status=TaskStatus(payload.get("status", TaskStatus.CREATED.value)),
        output=payload.get("output"),
        errors=list(payload.get("errors", [])),
    )


def _task_payload(task: Task) -> dict[str, Any]:
    payload = {
        "goal": task.goal,
        "input": task.input,
        "task_id": task.task_id,
        "parent_task_id": task.parent_task_id,
        "required_capabilities": sorted(task.required_capabilities),
        "allowed_tools": sorted(task.allowed_tools),
        "retry_safe": task.retry_safe,
        "status": task.status.value,
        "output": task.output,
        "errors": task.errors,
    }
    # LangGraph checkpointers need serializable state. Fail clearly rather than
    # silently dropping artifacts or persisting an opaque Python object.
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Task checkpoint state must be JSON serializable") from exc
    return payload


def build_langgraph_app(
    orchestrator: MasterOrchestrator,
    planner: DynamicPlanner,
    checkpointer: Any = None,
) -> Any:
    """Build a LangGraph app; pass a durable LangGraph checkpointer in production."""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise RuntimeError(
            "LangGraph is optional. Install the 'langgraph' extra to use this adapter."
        ) from exc

    async def run_orchestration(state: OrchestrationState) -> OrchestrationState:
        task = _task_from_payload(state["task"])
        outcome = await orchestrator.execute_task(task, planner)
        if isinstance(outcome, FailureReport):
            return {
                "task": _task_payload(task),
                "failure": outcome.to_dict(),
                "result": None,
            }
        return {
            "task": _task_payload(task),
            "failure": None,
            "result": outcome,
        }

    graph = StateGraph(OrchestrationState)
    graph.add_node("trusted_master_orchestrator", run_orchestration)
    graph.add_edge(START, "trusted_master_orchestrator")
    graph.add_edge("trusted_master_orchestrator", END)
    return graph.compile(checkpointer=checkpointer)


def initial_graph_state(task: Task) -> OrchestrationState:
    """Create a JSON-safe graph input from a validated task contract."""
    return {"task": _task_payload(task), "result": None, "failure": None}
