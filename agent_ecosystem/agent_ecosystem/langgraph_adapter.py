"""Explicit LangGraph plan, dispatch, verify, and recovery workflow.

LangGraph owns workflow transitions; the trusted orchestrator remains the only
component allowed to invoke registered handlers and enforce worker/tool policy.
"""
from __future__ import annotations

import json
from typing import Any, TypedDict

from .orchestrator import MasterOrchestrator, WorkerAssignment
from .planning import DynamicPlanner
from .recovery import FailureAttempt, FailureKind, FailureReport, classify_failure, safe_error_message
from .tasks import Task, TaskStatus


class OrchestrationState(TypedDict, total=False):
    task: dict[str, Any]
    plan_summary: str
    assignments: list[dict[str, Any]]
    results: list[Any] | None
    result: list[Any] | None
    failure: dict[str, Any] | None
    verified: bool


def _task_from_payload(payload: dict[str, Any]) -> Task:
    return Task(
        goal=payload["goal"],
        input=payload["input"],
        task_id=payload["task_id"],
        parent_task_id=payload.get("parent_task_id"),
        assigned_role=payload.get("assigned_role"),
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
        "assigned_role": task.assigned_role,
        "required_capabilities": sorted(task.required_capabilities),
        "allowed_tools": sorted(task.allowed_tools),
        "retry_safe": task.retry_safe,
        "status": task.status.value,
        "output": task.output,
        "errors": task.errors,
    }
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Task checkpoint state must be JSON serializable") from exc
    return payload


def _failure_payload(report: FailureReport) -> dict[str, Any]:
    return report.to_dict()


def build_langgraph_app(
    orchestrator: MasterOrchestrator,
    planner: DynamicPlanner,
    checkpointer: Any = None,
    interrupt_before: list[str] | None = None,
) -> Any:
    """Build a graph with separate planning, dispatch, verification and recovery nodes."""
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError as exc:
        raise RuntimeError(
            "LangGraph is optional. Install the 'langgraph' extra to use this adapter."
        ) from exc

    async def plan_node(state: OrchestrationState) -> OrchestrationState:
        task = _task_from_payload(state["task"])
        task.status = TaskStatus.RUNNING
        orchestrator._checkpoint(task)
        try:
            plan = await planner.plan(task)
            assignments = [
                {"role": role, "task": _task_payload(subtask)}
                for role, subtask in plan.to_tasks(task)
            ]
            task.output = {
                "plan_summary": plan.summary,
                "subtask_ids": [item["task"]["task_id"] for item in assignments],
            }
            orchestrator._checkpoint(task)
            # Persist children before any handler can run.
            for item in assignments:
                orchestrator._checkpoint(_task_from_payload(item["task"]))
            return {
                "task": _task_payload(task),
                "plan_summary": plan.summary,
                "assignments": assignments,
                "results": None,
                "result": None,
                "failure": None,
                "verified": False,
            }
        except Exception as exc:
            kind = classify_failure(exc)
            task.status = TaskStatus.FAILED
            message = safe_error_message(exc)
            task.errors.append({
                "component": "planner",
                "kind": kind.value,
                "message": message,
                "recovery_action": orchestrator._suggest_recovery(kind),
            })
            orchestrator._checkpoint(task)
            report = FailureReport(
                task_id=task.task_id,
                summary="Task planning failed",
                attempts=[FailureAttempt(
                    component="planner",
                    kind=kind,
                    message=message,
                    recovery_action=orchestrator._suggest_recovery(kind),
                    recoverable=False,
                )],
                next_steps=["Review the planner diagnostic and correct the plan/provider configuration before resubmitting."],
            )
            return {"task": _task_payload(task), "failure": _failure_payload(report), "results": None}

    async def dispatch_node(state: OrchestrationState) -> OrchestrationState:
        task = _task_from_payload(state["task"])
        assignments = [
            WorkerAssignment(item["role"], _task_from_payload(item["task"]))
            for item in state.get("assignments", [])
        ]
        # When durable task checkpoints are configured, dispatch through the
        # resume path even on the first attempt. If LangGraph re-enters this node
        # after interruption, completed children are reused and only safely
        # restorable children are dispatched again.
        if orchestrator.checkpoint_store is not None:
            outcome = await orchestrator.resume_task(task.task_id)
        else:
            outcome = await orchestrator.execute(assignments)
        if isinstance(outcome, FailureReport):
            task.status = TaskStatus.FAILED
            task.errors.extend({
                "component": attempt.component,
                "kind": attempt.kind.value,
                "message": attempt.message,
                "recovery_action": attempt.recovery_action,
            } for attempt in outcome.attempts)
            orchestrator._checkpoint(task)
            return {
                "task": _task_payload(task),
                "assignments": state.get("assignments", []),
                "plan_summary": state.get("plan_summary", task.goal),
                "results": None,
                "result": None,
                "failure": _failure_payload(outcome),
            }
        return {
            "task": _task_payload(task),
            "assignments": state.get("assignments", []),
            "plan_summary": state.get("plan_summary", task.goal),
            "results": outcome,
            "result": outcome,
            "failure": None,
        }

    async def verify_node(state: OrchestrationState) -> OrchestrationState:
        task = _task_from_payload(state["task"])
        assignments = state.get("assignments", [])
        results = state.get("results")
        if results is None or len(results) != len(assignments):
            kind = FailureKind.INVALID_OUTPUT
            message = "Dispatch result count does not match the planned assignment count"
            task.status = TaskStatus.FAILED
            task.errors.append({
                "component": "verifier",
                "kind": kind.value,
                "message": message,
                "recovery_action": "reconcile child task checkpoints before retrying",
            })
            orchestrator._checkpoint(task)
            report = FailureReport(
                task_id=task.task_id,
                summary="Task verification failed",
                attempts=[FailureAttempt(
                    component="verifier", kind=kind, message=message,
                    recovery_action="reconcile child task checkpoints before retrying",
                    recoverable=False,
                )],
                next_steps=["Inspect child checkpoints; do not blindly replay work that may have side effects."],
            )
            return {"task": _task_payload(task), "failure": _failure_payload(report), "verified": False}

        task.output = {
            "plan_summary": state.get("plan_summary", task.goal),
            "subtask_ids": [item["task"]["task_id"] for item in assignments],
            "results": results,
        }
        task.status = TaskStatus.COMPLETED
        orchestrator._checkpoint(task)
        return {"task": _task_payload(task), "verified": True}

    async def recovery_node(state: OrchestrationState) -> OrchestrationState:
        # Worker-level bounded recovery has already been attempted by the trusted
        # orchestrator. This node preserves its report and never edits host code.
        task = _task_from_payload(state["task"])
        task.status = TaskStatus.FAILED
        orchestrator._checkpoint(task)
        return {"task": _task_payload(task), "verified": False}

    graph = StateGraph(OrchestrationState)
    graph.add_node("plan", plan_node)
    graph.add_node("dispatch", dispatch_node)
    graph.add_node("verify", verify_node)
    graph.add_node("recover", recovery_node)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges(
        "plan",
        lambda state: "recover" if state.get("failure") else "dispatch",
        {"dispatch": "dispatch", "recover": "recover"},
    )
    graph.add_conditional_edges(
        "dispatch",
        lambda state: "recover" if state.get("failure") else "verify",
        {"verify": "verify", "recover": "recover"},
    )
    graph.add_edge("verify", END)
    graph.add_edge("recover", END)
    return graph.compile(checkpointer=checkpointer, interrupt_before=interrupt_before)


def initial_graph_state(task: Task) -> OrchestrationState:
    """Create a JSON-safe graph input from a validated task contract."""
    return {
        "task": _task_payload(task),
        "plan_summary": "",
        "assignments": [],
        "results": None,
        "result": None,
        "failure": None,
        "verified": False,
    }
