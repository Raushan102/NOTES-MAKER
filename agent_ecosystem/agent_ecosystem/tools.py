"""Allow-listed tool execution with both role-level and task-level grants."""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .policy import ToolDefinition, ToolRegistry


ToolHandler = Callable[..., Any | Awaitable[Any]]


@dataclass(frozen=True)
class ToolGrant:
    role_tools: frozenset[str]
    task_tools: frozenset[str]
    task_id: str | None = None
    parent_task_id: str | None = None
    role_name: str | None = None


@dataclass(frozen=True)
class ToolContext:
    task_id: str
    parent_task_id: str | None = None
    role_name: str = ""


class ToolExecutor:
    """Trusted bootstrap registers handlers; workers only invoke granted names."""

    def __init__(self, registry: ToolRegistry | None = None) -> None:
        self.registry = registry or ToolRegistry()
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, definition: ToolDefinition, handler: ToolHandler) -> None:
        self.registry.register(definition)
        self._handlers[definition.name] = handler

    def definitions(self, names: frozenset[str]) -> tuple[ToolDefinition, ...]:
        return tuple(self.registry.get(name) for name in sorted(names))

    async def invoke(
        self,
        name: str,
        arguments: dict[str, Any],
        grant: ToolGrant,
    ) -> Any:
        self.registry.authorize(name, grant.role_tools, grant.task_tools)
        handler = self._handlers[name]
        parameters = inspect.signature(handler).parameters
        if len(parameters) >= 2:
            if not grant.task_id:
                raise PermissionError("This tool requires trusted task context")
            result = handler(arguments, ToolContext(task_id=grant.task_id, parent_task_id=grant.parent_task_id, role_name=grant.role_name or ""))
        else:
            result = handler(arguments)
        if inspect.isawaitable(result):
            return await result
        return result
