"""Bounded-concurrency orchestration with policy-checked worker recovery."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Sequence

from .agents import AgentRegistry, AgentRole
from .checkpoints import CheckpointStore
from .recovery import FailureAttempt, FailureKind, FailureReport, classify_failure, safe_error_message
from .tasks import Task, TaskStatus


@dataclass(frozen=True)
class WorkerAssignment:
    role: str
    task: Task


class MasterOrchestrator:
    """Dispatch trusted roles and recover only explicitly retry-safe tasks."""

    _TRANSIENT_FAILURES = {
        FailureKind.RATE_LIMIT,
        FailureKind.TIMEOUT,
        FailureKind.PROVIDER_UNAVAILABLE,
    }

    def __init__(
        self,
        agents: AgentRegistry,
        max_workers: int = 4,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.0,
        checkpoint_store: CheckpointStore | None = None,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds cannot be negative")
        self.agents = agents
        self.max_workers = max_workers
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.checkpoint_store = checkpoint_store
        self._semaphore = asyncio.Semaphore(max_workers)

    def _checkpoint(self, task: Task) -> None:
        if self.checkpoint_store is not None:
            self.checkpoint_store.save(task)

    @staticmethod
    def _supports(role: AgentRole, task: Task) -> bool:
        return (
            task.required_capabilities.issubset(role.capabilities)
            and task.allowed_tools.issubset(role.allowed_tools)
        )

    def _replacement_roles(self, task: Task, current_role: str) -> list[str]:
        return [
            role.name
            for role in self.agents.list_roles()
            if role.name != current_role and self._supports(role, task)
        ]

    async def _run_one(self, assignment: WorkerAssignment) -> tuple[Any, list[FailureAttempt]]:
        task = assignment.task
        current_role = assignment.role
        failures: list[FailureAttempt] = []
        tried_roles: set[str] = set()

        for attempt_number in range(self.max_retries + 1):
            role = self.agents.get(current_role)
            if not self._supports(role, task):
                task.status = TaskStatus.FAILED
                task.errors.append({
                    "component": current_role,
                    "kind": FailureKind.PERMISSION_DENIED.value,
                    "message": "Assigned role lacks required capabilities or task tool grants",
                    "recovery_action": self._suggest_recovery(FailureKind.PERMISSION_DENIED),
                })
                self._checkpoint(task)
                raise PermissionError(
                    f"Role '{role.name}' lacks required capabilities or task tool grants"
                )
            tried_roles.add(current_role)
            try:
                async with self._semaphore:
                    task.status = TaskStatus.RUNNING
                    self._checkpoint(task)
                    result = await role.handler(task)
                task.output = result
                task.status = TaskStatus.COMPLETED
                self._checkpoint(task)
                return result, failures
            except Exception as exc:
                kind = classify_failure(exc)
                failures.append(FailureAttempt(
                    component=current_role,
                    kind=kind,
                    message=safe_error_message(exc),
                    recovery_action=self._suggest_recovery(kind),
                    recoverable=kind in self._TRANSIENT_FAILURES,
                ))
                task.errors.append({
                    "component": current_role,
                    "kind": kind.value,
                    "message": safe_error_message(exc),
                    "recovery_action": self._suggest_recovery(kind),
                })
                self._checkpoint(task)

                # Retrying a handler may repeat side effects. Require an explicit
                # idempotency/retry-safety declaration on the task contract.
                if (
                    not task.retry_safe
                    or kind not in self._TRANSIENT_FAILURES
                    or attempt_number >= self.max_retries
                    or not self._replacement_roles(task, current_role)
                ):
                    task.status = TaskStatus.FAILED
                    self._checkpoint(task)
                    raise

                if self.retry_backoff_seconds:
                    await asyncio.sleep(self.retry_backoff_seconds * (2 ** attempt_number))

                replacements = [
                    name for name in self._replacement_roles(task, current_role)
                    if name not in tried_roles
                ]
                # Reassignment is only useful when a distinct compatible role
                # exists. Do not repeat the same worker merely to consume retries.
                current_role = replacements[0]

        task.status = TaskStatus.FAILED
        raise RuntimeError("Worker recovery exhausted without a result")

    async def execute(self, assignments: Sequence[WorkerAssignment]) -> list[Any] | FailureReport:
        results: list[Any] = [None] * len(assignments)
        failures: list[FailureAttempt] = []

        async def run_index(index: int, assignment: WorkerAssignment) -> None:
            try:
                results[index], _recovered_attempts = await self._run_one(assignment)
            except Exception as exc:
                assignment.task.status = TaskStatus.FAILED
                kind = classify_failure(exc)
                # _run_one records detailed worker attempts on the task. Preserve
                # those exact attempts in the aggregate report.
                recorded = assignment.task.errors
                if recorded:
                    for item in recorded:
                        failures.append(FailureAttempt(
                            component=str(item["component"]),
                            kind=FailureKind(item["kind"]),
                            message=str(item["message"]),
                            recovery_action=item.get("recovery_action"),
                            recoverable=FailureKind(item["kind"]) in self._TRANSIENT_FAILURES,
                        ))
                else:
                    message = safe_error_message(exc)
                    action = self._suggest_recovery(kind)
                    assignment.task.errors.append({
                        "component": assignment.role,
                        "kind": kind.value,
                        "message": message,
                        "recovery_action": action,
                    })
                    self._checkpoint(assignment.task)
                    failures.append(FailureAttempt(
                        component=assignment.role,
                        kind=kind,
                        message=message,
                        recovery_action=action,
                        recoverable=kind in self._TRANSIENT_FAILURES,
                    ))

        await asyncio.gather(*(run_index(i, item) for i, item in enumerate(assignments)))
        failed_tasks = [item.task for item in assignments if item.task.status == TaskStatus.FAILED]
        if failed_tasks:
            return FailureReport(
                task_id=failed_tasks[0].parent_task_id or failed_tasks[0].task_id,
                summary=f"{len(failed_tasks)} of {len(assignments)} worker assignments failed",
                attempts=failures,
                next_steps=[
                    "Review worker diagnostics. Only transient failures on tasks marked retry_safe are retried automatically.",
                    "Correct permanent configuration or permission errors before resubmitting the task.",
                ],
            )
        return results

    async def execute_task(self, task: Task, planner: Any) -> list[Any] | FailureReport:
        """Plan a root task dynamically, then execute its registered worker assignments."""
        task.status = TaskStatus.RUNNING
        try:
            self._checkpoint(task)
            plan = await planner.plan(task)
            assignments = [
                WorkerAssignment(role, subtask)
                for role, subtask in plan.to_tasks(task)
            ]
            task.output = {
                "plan_summary": plan.summary,
                "subtask_ids": [subtask.task_id for _, subtask in assignments],
            }
            self._checkpoint(task)
            # Persist the complete child-task set before dispatch so a process
            # interruption cannot lose work that was planned but not yet started.
            for assignment in assignments:
                self._checkpoint(assignment.task)
            result = await self.execute(assignments)
            if isinstance(result, FailureReport):
                task.status = TaskStatus.FAILED
                task.errors.extend({
                    "component": attempt.component,
                    "kind": attempt.kind.value,
                    "message": attempt.message,
                    "recovery_action": attempt.recovery_action,
                } for attempt in result.attempts)
                self._checkpoint(task)
                return result
            task.output = {
                "plan_summary": plan.summary,
                "subtask_ids": [subtask.task_id for _, subtask in assignments],
                "results": result,
            }
            task.status = TaskStatus.COMPLETED
            self._checkpoint(task)
            return result
        except Exception as exc:
            task.status = TaskStatus.FAILED
            kind = classify_failure(exc)
            task.errors.append({
                "component": "master_orchestrator",
                "kind": kind.value,
                "message": safe_error_message(exc),
                "recovery_action": self._suggest_recovery(kind),
            })
            self._checkpoint(task)
            return FailureReport(
                task_id=task.task_id,
                summary="Task planning or orchestration failed",
                attempts=[FailureAttempt(
                    component="master_orchestrator",
                    kind=kind,
                    message=safe_error_message(exc),
                    recovery_action=self._suggest_recovery(kind),
                    recoverable=kind in self._TRANSIENT_FAILURES,
                )],
                next_steps=["Inspect the diagnostic and correct the plan/provider configuration before retrying."],
            )

    @staticmethod
    def _suggest_recovery(kind: FailureKind) -> str:
        return {
            FailureKind.RATE_LIMIT: "cool down provider and route to a compatible fallback",
            FailureKind.TIMEOUT: "retry safely with bounded backoff or reassign to a compatible worker",
            FailureKind.PROVIDER_UNAVAILABLE: "mark provider unhealthy and select a compatible fallback",
            FailureKind.INVALID_CREDENTIALS: "stop retries and correct the provider credential configuration",
            FailureKind.CONTEXT_LIMIT: "replan into smaller context-safe subtasks",
            FailureKind.PERMISSION_DENIED: "stop and review the role/task permission grants",
            FailureKind.INVALID_OUTPUT: "validate and request a constrained output repair",
            FailureKind.TOOL_FAILURE: "retry only if transient or select an approved alternate tool",
            FailureKind.UNKNOWN: "inspect diagnostics before retrying",
        }[kind]
