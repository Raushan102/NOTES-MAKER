"""Trusted, explicitly registered recovery handlers.

Handlers are application/bootstrap code, never model-generated code. The registry
contains no default handlers; unsupported recovery actions remain manual review.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence

from .recovery import RecoveryAction, RecoveryPlan
from .tasks import Task


@dataclass(frozen=True)
class RecoveryContext:
    task: Task
    role_name: str
    error: BaseException
    plan: RecoveryPlan


@dataclass(frozen=True)
class RecoveryResult:
    """Typed result returned by trusted handlers.

    CHUNK_CONTEXT handlers return child WorkerAssignment objects in
    assignments. REPAIR_OUTPUT handlers return output. ALTERNATE_TOOL handlers
    return output and must invoke their tool through ToolExecutor themselves.
    """
    output: Any = None
    assignments: Sequence[Any] = ()
    metadata: dict[str, Any] | None = None


RecoveryHandler = Callable[[RecoveryContext], Any | Awaitable[Any]]
OutputValidator = Callable[[Any], bool]


@dataclass(frozen=True)
class RegisteredRecoveryHandler:
    handler: RecoveryHandler
    validator: OutputValidator | None = None


class RecoveryHandlerRegistry:
    """Registry of trusted callbacks installed by application bootstrap."""

    def __init__(self) -> None:
        self._handlers: dict[RecoveryAction, RegisteredRecoveryHandler] = {}
        self._alternate_tools: dict[str, RecoveryHandler] = {}

    def register(
        self,
        action: RecoveryAction,
        handler: RecoveryHandler,
        *,
        validator: OutputValidator | None = None,
    ) -> None:
        if action in {RecoveryAction.MANUAL_REVIEW, RecoveryAction.BACKOFF_RETRY,
                      RecoveryAction.REASSIGN_WORKER}:
            raise ValueError(f"{action.value} is controlled directly by the orchestrator")
        if action == RecoveryAction.REPAIR_OUTPUT and validator is None:
            raise ValueError("Output repair handlers require a strict output validator")
        if action in self._handlers:
            raise ValueError(f"Recovery handler already registered: {action.value}")
        self._handlers[action] = RegisteredRecoveryHandler(handler, validator)

    def has(self, action: RecoveryAction) -> bool:
        if action == RecoveryAction.ALTERNATE_TOOL:
            return bool(self._alternate_tools)
        return action in self._handlers

    def get(self, action: RecoveryAction) -> RegisteredRecoveryHandler:
        try:
            return self._handlers[action]
        except KeyError as exc:
            raise KeyError(f"No trusted recovery handler registered for {action.value}") from exc

    async def invoke(self, action: RecoveryAction, context: RecoveryContext) -> Any:
        registered = self.get(action)
        result = registered.handler(context)
        if inspect.isawaitable(result):
            result = await result
        return result

    def validate_output(self, action: RecoveryAction, output: Any) -> bool:
        registered = self.get(action)
        return bool(registered.validator and registered.validator(output))

    def register_alternate_tool(self, name: str, handler: RecoveryHandler) -> None:
        if not name.strip() or name in self._alternate_tools:
            raise ValueError("Alternate tool name must be non-empty and unique")
        self._alternate_tools[name] = handler

    def available_alternate_tools(
        self, role_tools: frozenset[str], task_tools: frozenset[str]
    ) -> frozenset[str]:
        return frozenset(self._alternate_tools).intersection(role_tools, task_tools)

    async def invoke_alternate_tool(self, name: str, context: RecoveryContext) -> Any:
        if name not in self._alternate_tools:
            raise KeyError(f"No trusted alternate tool handler registered: {name}")
        result = self._alternate_tools[name](context)
        if inspect.isawaitable(result):
            result = await result
        return result
