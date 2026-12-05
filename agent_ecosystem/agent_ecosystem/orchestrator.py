"""Bounded-concurrency orchestration with policy-checked worker recovery."""
from __future__ import annotations

import asyncio
import inspect
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Sequence

from .agents import AgentRegistry, AgentRole
from .checkpoints import CheckpointStore
from .recovery import (FailureAttempt, FailureIntelligenceEngine, FailureKind, FailureReport, RecoveryAction, classify_failure, safe_error_message)
from .recovery_handlers import RecoveryContext, RecoveryHandlerRegistry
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
        resume_lease_seconds: int = 300,
        resume_heartbeat_seconds: float | None = None,
        max_recovery_actions: int | None = None,
        recovery_handlers: RecoveryHandlerRegistry | None = None,
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds cannot be negative")
        if not 1 <= resume_lease_seconds <= 3600:
            raise ValueError("resume_lease_seconds must be between 1 and 3600")
        heartbeat = resume_heartbeat_seconds if resume_heartbeat_seconds is not None else resume_lease_seconds / 3
        if heartbeat <= 0 or heartbeat >= resume_lease_seconds:
            raise ValueError("resume_heartbeat_seconds must be positive and shorter than the lease")
        recovery_budget = max_retries if max_recovery_actions is None else max_recovery_actions
        if recovery_budget < 0:
            raise ValueError("max_recovery_actions cannot be negative")
        self.max_recovery_actions = recovery_budget
        self.failure_intelligence = FailureIntelligenceEngine()
        self.recovery_handlers = recovery_handlers or RecoveryHandlerRegistry()
        self.agents = agents
        self.max_workers = max_workers
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.checkpoint_store = checkpoint_store
        self.resume_lease_seconds = resume_lease_seconds
        self.resume_heartbeat_seconds = heartbeat
        self._semaphore = asyncio.Semaphore(max_workers)

    async def resume_task(self, parent_task_id: str) -> list[Any] | FailureReport:
        """Resume a parent under an atomic lease to prevent concurrent dispatch."""
        store = self.checkpoint_store
        if (
            store is None
            or not hasattr(store, "acquire_resume_lease")
            or not hasattr(store, "renew_resume_lease")
            or not hasattr(store, "release_resume_lease")
        ):
            raise RuntimeError("Parent resume requires checkpoint storage with acquire/renew/release lease support")
        lease_token = store.acquire_resume_lease(parent_task_id, self.resume_lease_seconds)
        if lease_token is None:
            return FailureReport(
                task_id=parent_task_id,
                summary="Parent task is already being resumed by another runtime",
                next_steps=["Wait for the active resume lease to finish or expire before trying again."],
            )

        async def maintain_lease() -> bool:
            while True:
                await asyncio.sleep(self.resume_heartbeat_seconds)
                if not store.renew_resume_lease(
                    parent_task_id, lease_token, self.resume_lease_seconds
                ):
                    return False

        operation = asyncio.create_task(self._resume_task_unleased(parent_task_id))
        heartbeat = asyncio.create_task(maintain_lease())
        try:
            done, _pending = await asyncio.wait(
                {operation, heartbeat}, return_when=asyncio.FIRST_COMPLETED
            )
            if operation in done:
                heartbeat.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat
                return await operation

            # Ownership was lost. Stop dispatch orchestration rather than
            # continuing under a lease another runtime may now hold.
            operation.cancel()
            with suppress(asyncio.CancelledError):
                await operation
            return FailureReport(
                task_id=parent_task_id,
                summary="Parent resume lease was lost; orchestration was cancelled",
                next_steps=[
                    "Inspect child checkpoints and reconcile any in-flight side effects before resuming.",
                    "Only retry interrupted children that are explicitly marked retry_safe.",
                ],
            )
        finally:
            heartbeat.cancel()
            operation.cancel() if not operation.done() else None
            with suppress(asyncio.CancelledError):
                await heartbeat
            with suppress(asyncio.CancelledError):
                await operation
            store.release_resume_lease(parent_task_id, lease_token)

    async def _resume_task_unleased(self, parent_task_id: str) -> list[Any] | FailureReport:
        """Resume a planned parent from child checkpoints without replaying completed work.

        Incomplete retry-safe children may be restored and dispatched. Any child
        with ambiguous side effects, missing role metadata, or terminal failure
        blocks automatic resume and is reported for operator reconciliation.
        """
        if self.checkpoint_store is None or not hasattr(self.checkpoint_store, "list_children"):
            raise RuntimeError("Parent/child resume requires a checkpoint store with list_children()")
        parent_checkpoint = self.checkpoint_store.load(parent_task_id)
        if parent_checkpoint is None:
            raise KeyError(f"No checkpoint found for parent task: {parent_task_id}")
        if not isinstance(parent_checkpoint.output, dict):
            raise ValueError("Parent checkpoint has no persisted execution plan")
        expected_ids = parent_checkpoint.output.get("subtask_ids")
        if not isinstance(expected_ids, list) or not expected_ids:
            raise ValueError("Parent checkpoint does not contain child task IDs")

        child_checkpoints = self.checkpoint_store.list_children(parent_task_id)
        by_id = {item.task_id: item for item in child_checkpoints}
        if any(task_id not in by_id for task_id in expected_ids):
            raise RuntimeError("One or more planned child checkpoints are missing")

        results: list[Any] = []
        pending: list[WorkerAssignment] = []
        for child_id in expected_ids:
            checkpoint = by_id[child_id]
            if checkpoint.status == TaskStatus.COMPLETED:
                results.append(checkpoint.output)
                continue
            if checkpoint.status in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
                return FailureReport(
                    task_id=parent_task_id,
                    summary=f"Child task {child_id} is terminal ({checkpoint.status.value})",
                    next_steps=["Reconcile the child task and explicitly create a safe retry before resuming the parent."],
                )
            if not checkpoint.assigned_role:
                return FailureReport(
                    task_id=parent_task_id,
                    summary=f"Child task {child_id} has no persisted worker role",
                    next_steps=["Restore the task's trusted role assignment before resuming."],
                )
            try:
                restored = self.checkpoint_store.restore_task(child_id)
                role = self.agents.get(checkpoint.assigned_role)
            except Exception as exc:
                return FailureReport(
                    task_id=parent_task_id,
                    summary=f"Child task {child_id} cannot be safely restored",
                    attempts=[FailureAttempt(
                        component="checkpoint_store",
                        kind=classify_failure(exc),
                        message=safe_error_message(exc),
                        recovery_action="reconcile possible external side effects before retrying",
                        recoverable=False,
                    )],
                    next_steps=["Inspect the child checkpoint and reconcile external side effects before resubmitting."],
                )
            if not self._supports(role, restored):
                return FailureReport(
                    task_id=parent_task_id,
                    summary=f"Persisted worker role '{role.name}' no longer satisfies child permissions",
                    next_steps=["Review current registered-role capabilities and tool grants; do not bypass policy."],
                )
            pending.append(WorkerAssignment(role.name, restored))

        if pending:
            dispatched = await self.execute(pending)
            if isinstance(dispatched, FailureReport):
                return dispatched
            result_by_id = {assignment.task.task_id: value for assignment, value in zip(pending, dispatched)}
        else:
            result_by_id = {}

        ordered_results = []
        for child_id in expected_ids:
            checkpoint = self.checkpoint_store.load(child_id)
            if checkpoint is None or checkpoint.status != TaskStatus.COMPLETED:
                return FailureReport(
                    task_id=parent_task_id,
                    summary=f"Child task {child_id} did not reach completed status",
                    next_steps=["Inspect the child checkpoint before attempting another resume."],
                )
            ordered_results.append(checkpoint.output)

        parent = Task(
            goal=parent_checkpoint.goal,
            input=parent_checkpoint.input,
            task_id=parent_checkpoint.task_id,
            parent_task_id=parent_checkpoint.parent_task_id,
            assigned_role=parent_checkpoint.assigned_role,
            required_capabilities=frozenset(parent_checkpoint.required_capabilities),
            allowed_tools=frozenset(parent_checkpoint.allowed_tools),
            retry_safe=parent_checkpoint.retry_safe,
            status=TaskStatus.RUNNING,
            output=parent_checkpoint.output,
            errors=list(parent_checkpoint.errors),
        )
        parent.output = {
            "plan_summary": parent_checkpoint.output.get("plan_summary", parent.goal),
            "subtask_ids": expected_ids,
            "results": ordered_results,
        }
        parent.status = TaskStatus.COMPLETED
        self._checkpoint(parent)
        return ordered_results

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
            if role.name != current_role and role.dispatchable and self._supports(role, task)
        ]

    async def _run_one(self, assignment: WorkerAssignment) -> tuple[Any, list[FailureAttempt]]:
        task = assignment.task
        current_role = assignment.role
        failures: list[FailureAttempt] = []
        tried_roles: set[str] = set()
        recovery_actions_used = 0
        attempt_number = 0

        while True:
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
                replacements = [
                    name for name in self._replacement_roles(task, current_role)
                    if name not in tried_roles
                ]
                other_registered_roles = [
                    role.name for role in self.agents.list_roles()
                    if role.name != current_role
                ]
                recovery_tools = self.recovery_handlers.available_alternate_tools(
                    role.allowed_tools, task.allowed_tools
                )
                recovery_plan = self.failure_intelligence.plan(
                    task,
                    exc,
                    available_tools=recovery_tools,
                    compatible_alternate_worker=bool(replacements),
                    model_fallback_available=self.recovery_handlers.has(RecoveryAction.ROUTE_FALLBACK),
                    output_repair_available=self.recovery_handlers.has(RecoveryAction.REPAIR_OUTPUT),
                    supports_context_chunking=self.recovery_handlers.has(RecoveryAction.CHUNK_CONTEXT),
                )
                proposed = recovery_plan.actions[0]
                action = proposed
                can_recover = recovery_actions_used < self.max_recovery_actions

                # A recovery plan is advisory. Enforce the execution budget and
                # re-check task safety/capabilities at the point of dispatch.
                if not can_recover:
                    action = RecoveryAction.MANUAL_REVIEW
                elif proposed == RecoveryAction.REASSIGN_WORKER:
                    if not task.retry_safe or not replacements:
                        action = RecoveryAction.MANUAL_REVIEW
                    else:
                        next_role = replacements[0]
                elif proposed == RecoveryAction.BACKOFF_RETRY:
                    # Do not repeatedly invoke a worker when other registered
                    # roles exist but fail the task's capability/tool-grant
                    # requirements. That is a policy mismatch, not a transient
                    # condition that same-worker backoff can solve.
                    if not task.retry_safe or other_registered_roles:
                        action = RecoveryAction.MANUAL_REVIEW
                elif proposed in {
                    RecoveryAction.CHUNK_CONTEXT,
                    RecoveryAction.REPAIR_OUTPUT,
                    RecoveryAction.ALTERNATE_TOOL,
                    RecoveryAction.ROUTE_FALLBACK,
                }:
                    if not self.recovery_handlers.has(proposed):
                        action = RecoveryAction.MANUAL_REVIEW
                    elif proposed == RecoveryAction.ALTERNATE_TOOL:
                        selected = recovery_plan.selected_tool
                        if (
                            not selected
                            or selected not in role.allowed_tools
                            or selected not in task.allowed_tools
                            or selected not in recovery_tools
                        ):
                            action = RecoveryAction.MANUAL_REVIEW
                        else:
                            context = RecoveryContext(task, current_role, exc, recovery_plan)
                            try:
                                recovered_output = await self.recovery_handlers.invoke_alternate_tool(
                                    selected, context
                                )
                                task.output = recovered_output
                                task.status = TaskStatus.COMPLETED
                                task.errors.append({
                                    "component": "recovery_handler",
                                    "kind": kind.value,
                                    "message": "Task recovered using an already-granted alternate tool",
                                    "recovery_action": proposed.value,
                                    "selected_alternate_tool": selected,
                                    "recovery_attempt": recovery_actions_used + 1,
                                    "recovery_budget": self.max_recovery_actions,
                                })
                                self._checkpoint(task)
                                return recovered_output, failures
                            except Exception as handler_error:
                                exc = handler_error
                                kind = classify_failure(handler_error)
                                action = RecoveryAction.MANUAL_REVIEW
                    else:
                        context = RecoveryContext(task, current_role, exc, recovery_plan)
                        try:
                            handler_result = await self.recovery_handlers.invoke(proposed, context)
                            if proposed == RecoveryAction.CHUNK_CONTEXT:
                                child_assignments = getattr(handler_result, "assignments", None)
                                if not isinstance(child_assignments, (list, tuple)) or not child_assignments:
                                    raise ValueError("Chunk handler must return non-empty WorkerAssignment objects")
                                for child in child_assignments:
                                    if not isinstance(child, WorkerAssignment):
                                        raise TypeError("Chunk handler returned an untrusted assignment type")
                                    if child.task.parent_task_id != task.task_id:
                                        raise ValueError("Chunk child must reference the failed task as parent")
                                    if not child.task.allowed_tools.issubset(task.allowed_tools):
                                        raise PermissionError("Chunk child attempted to expand task tool grants")
                                    child_role = self.agents.get(child.role)
                                    if not self._supports(child_role, child.task):
                                        raise PermissionError("Chunk child role lacks required capabilities or tool grants")
                                child_results = await self.execute(child_assignments)
                                if isinstance(child_results, FailureReport):
                                    raise RuntimeError("One or more context chunks failed")
                                recovered_output = child_results
                            else:
                                recovered_output = getattr(handler_result, "output", handler_result)
                                if proposed == RecoveryAction.REPAIR_OUTPUT and not self.recovery_handlers.validate_output(
                                    proposed, recovered_output
                                ):
                                    raise ValueError("Repaired output failed the registered strict output validator")
                            task.output = recovered_output
                            task.status = TaskStatus.COMPLETED
                            task.errors.append({
                                "component": "recovery_handler",
                                "kind": kind.value,
                                "message": "Task recovered by a registered trusted handler",
                                "recovery_action": proposed.value,
                                "recovery_attempt": recovery_actions_used + 1,
                                "recovery_budget": self.max_recovery_actions,
                            })
                            self._checkpoint(task)
                            return recovered_output, failures
                        except Exception as handler_error:
                            exc = handler_error
                            kind = classify_failure(handler_error)
                            action = RecoveryAction.MANUAL_REVIEW
                else:
                    action = RecoveryAction.MANUAL_REVIEW

                failures.append(FailureAttempt(
                    component=current_role,
                    kind=kind,
                    message=safe_error_message(exc),
                    recovery_action=action.value,
                    recoverable=action in {
                        RecoveryAction.REASSIGN_WORKER,
                        RecoveryAction.BACKOFF_RETRY,
                    },
                ))
                task.errors.append({
                    "component": current_role,
                    "kind": kind.value,
                    "message": safe_error_message(exc),
                    "recovery_action": action.value,
                    "recovery_rationale": recovery_plan.rationale,
                    "recovery_attempt": recovery_actions_used + 1 if action != RecoveryAction.MANUAL_REVIEW else recovery_actions_used,
                    "recovery_budget": self.max_recovery_actions,
                    "selected_alternate_tool": recovery_plan.selected_tool,
                })
                self._checkpoint(task)

                if action == RecoveryAction.MANUAL_REVIEW:
                    task.status = TaskStatus.FAILED
                    self._checkpoint(task)
                    raise

                recovery_actions_used += 1
                if self.retry_backoff_seconds:
                    await asyncio.sleep(
                        self.retry_backoff_seconds * (2 ** max(0, attempt_number))
                    )
                attempt_number += 1
                if action == RecoveryAction.REASSIGN_WORKER:
                    current_role = next_role
                # BACKOFF_RETRY deliberately retries the same trusted role;
                # it is permitted only for explicitly retry-safe tasks.

    async def execute(self, assignments: Sequence[WorkerAssignment]) -> list[Any] | FailureReport:
        results: list[Any] = [None] * len(assignments)
        failures: list[FailureAttempt] = []

        async def run_index(index: int, assignment: WorkerAssignment) -> None:
            try:
                results[index], _recovered_attempts = await self._run_one(assignment)
            except asyncio.CancelledError:
                # Explicitly retry-safe tasks remain resumable after an
                # interruption; tasks with possible side effects become terminal.
                assignment.task.status = (
                    TaskStatus.RUNNING if assignment.task.retry_safe else TaskStatus.CANCELLED
                )
                assignment.task.errors.append({
                    "component": assignment.role,
                    "kind": "cancelled",
                    "message": (
                        "Worker execution was interrupted; safe resume is permitted"
                        if assignment.task.retry_safe
                        else "Worker execution was cancelled; reconcile before resubmitting"
                    ),
                    "recovery_action": (
                        "resume only through the checkpoint store"
                        if assignment.task.retry_safe
                        else "reconcile before resubmitting"
                    ),
                })
                try:
                    self._checkpoint(assignment.task)
                except Exception:
                    pass
                raise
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

    async def execute_task(
        self, task: Task, planner: Any, *, result_merger: Any = None,
        on_progress: Any = None,
    ) -> Any | FailureReport:
        """Plan a root task dynamically, then execute its registered worker assignments."""
        async def report(stage: str, percent: int) -> None:
            if on_progress is None:
                return
            result = on_progress(stage, percent)
            if inspect.isawaitable(result):
                await result

        task.status = TaskStatus.RUNNING
        try:
            self._checkpoint(task)
            await report("Planning the task", 20)
            plan = await planner.plan(task)
            assignments = [
                WorkerAssignment(role, subtask)
                for role, subtask in plan.to_tasks(task)
            ]
            task.output = {
                "plan_summary": plan.summary,
                "subtask_ids": [assignment.task.task_id for assignment in assignments],
            }
            self._checkpoint(task)
            # Persist the complete child-task set before dispatch so a process
            # interruption cannot lose work that was planned but not yet started.
            for assignment in assignments:
                self._checkpoint(assignment.task)
            await report(f"Executing {len(assignments)} planned work packages", 35)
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
            await report("Combining worker results", 72)
            merged = await result_merger(task, plan, result) if result_merger is not None else None
            task.output = {
                "plan_summary": plan.summary,
                "subtask_ids": [assignment.task.task_id for assignment in assignments],
                "results": result,
                **({"merged_result": merged} if result_merger is not None else {}),
            }
            task.status = TaskStatus.COMPLETED
            self._checkpoint(task)
            await report("Final checks completed", 96)
            return merged if result_merger is not None else result
        except asyncio.CancelledError:
            task.status = TaskStatus.RUNNING if task.retry_safe else TaskStatus.CANCELLED
            task.errors.append({
                "component": "master_orchestrator",
                "kind": "cancelled",
                "message": (
                    "Task orchestration was interrupted; safe resume is permitted"
                    if task.retry_safe
                    else "Task orchestration was cancelled"
                ),
                "recovery_action": "reconcile child checkpoints before resubmitting",
            })
            try:
                self._checkpoint(task)
            except Exception:
                pass
            raise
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
