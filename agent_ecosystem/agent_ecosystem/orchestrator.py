"""Minimal bounded-concurrency orchestrator with explicit task diagnostics."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Sequence

from .agents import AgentRegistry
from .recovery import FailureAttempt, FailureReport, classify_failure, safe_error_message
from .tasks import Task, TaskStatus


@dataclass(frozen=True)
class WorkerAssignment:
    role: str
    task: Task


class MasterOrchestrator:
    def __init__(self, agents: AgentRegistry, max_workers: int = 4) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self.agents = agents
        self.max_workers = max_workers
        self._semaphore = asyncio.Semaphore(max_workers)

    async def _run_one(self, assignment: WorkerAssignment) -> Any:
        role = self.agents.get(assignment.role)
        missing = assignment.task.required_capabilities - role.capabilities
        if missing:
            raise ValueError(f"Role '{role.name}' lacks capabilities: {sorted(missing)}")
        if not assignment.task.allowed_tools.issubset(role.allowed_tools):
            raise PermissionError("Task requests tools not granted to the assigned role")
        async with self._semaphore:
            assignment.task.status = TaskStatus.RUNNING
            result = await role.handler(assignment.task)
            assignment.task.output = result
            assignment.task.status = TaskStatus.COMPLETED
            return result

    async def execute(self, assignments: Sequence[WorkerAssignment]) -> list[Any] | FailureReport:
        results: list[Any] = [None] * len(assignments)
        failures: list[FailureAttempt] = []

        async def run_index(index: int, assignment: WorkerAssignment) -> None:
            try:
                results[index] = await self._run_one(assignment)
            except Exception as exc:
                assignment.task.status = TaskStatus.FAILED
                kind = classify_failure(exc)
                failures.append(FailureAttempt(
                    component=assignment.role,
                    kind=kind,
                    message=safe_error_message(exc),
                    recovery_action=self._suggest_recovery(kind),
                    recoverable=kind not in {kind.INVALID_CREDENTIALS, kind.PERMISSION_DENIED},
                ))

        await asyncio.gather(*(run_index(i, item) for i, item in enumerate(assignments)))
        if failures:
            return FailureReport(
                task_id=assignments[0].task.parent_task_id or assignments[0].task.task_id if assignments else "empty",
                summary=f"{len(failures)} of {len(assignments)} worker assignments failed",
                attempts=failures,
                next_steps=["Review each failure and retry only after applying its classified recovery action."],
            )
        return results

    async def execute_task(self, task: Task, planner: Any) -> list[Any] | FailureReport:
        """Plan a root task dynamically, then execute its registered worker assignments."""
        task.status = TaskStatus.RUNNING
        try:
            plan = await planner.plan(task)
            assignments = [
                WorkerAssignment(role, subtask)
                for role, subtask in plan.to_tasks(task)
            ]
            result = await self.execute(assignments)
            if isinstance(result, FailureReport):
                task.status = TaskStatus.FAILED
                return result
            task.output = {"plan_summary": plan.summary, "results": result}
            task.status = TaskStatus.COMPLETED
            return result
        except Exception as exc:
            task.status = TaskStatus.FAILED
            kind = classify_failure(exc)
            return FailureReport(
                task_id=task.task_id,
                summary="Task planning or orchestration failed",
                attempts=[FailureAttempt(
                    component="master_orchestrator",
                    kind=kind,
                    message=safe_error_message(exc),
                    recovery_action=self._suggest_recovery(kind),
                    recoverable=kind not in {kind.INVALID_CREDENTIALS, kind.PERMISSION_DENIED},
                )],
                next_steps=["Inspect the diagnostic and correct the plan/provider configuration before retrying."],
            )

    @staticmethod
    def _suggest_recovery(kind: Any) -> str:
        return {
            kind.RATE_LIMIT: "cool down provider and route to a compatible fallback",
            kind.TIMEOUT: "retry with bounded backoff, then use a compatible fallback",
            kind.PROVIDER_UNAVAILABLE: "mark provider unhealthy and select a compatible fallback",
            kind.INVALID_CREDENTIALS: "stop retries and correct the provider credential configuration",
            kind.CONTEXT_LIMIT: "replan into smaller context-safe subtasks",
            kind.PERMISSION_DENIED: "stop and review the role/task permission grants",
            kind.INVALID_OUTPUT: "validate and request a constrained output repair",
            kind.TOOL_FAILURE: "retry only if transient or select an approved alternate tool",
            kind.UNKNOWN: "inspect diagnostics before retrying",
        }[kind]
