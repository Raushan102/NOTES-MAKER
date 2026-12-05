"""Deny-by-default tool grants and immutable host-source boundary."""
from __future__ import annotations

from dataclasses import dataclass


FORBIDDEN_TOOL_PREFIXES = (
    "host_filesystem.",
    "host_shell.",
    "git_write.",
    "application_source.",
    "database_admin.",
    "deployment.",
)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    risk: str = "low"


class PolicyDenied(PermissionError):
    pass


class ToolRegistry:
    """Only trusted bootstrap code can register explicitly scoped tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if tool.name.startswith(FORBIDDEN_TOOL_PREFIXES):
            raise PolicyDenied(f"Forbidden tool namespace: {tool.name}")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise PolicyDenied(f"Tool '{name}' is not registered") from exc

    def authorize(self, tool_name: str, role_grants: frozenset[str], task_grants: frozenset[str]) -> ToolDefinition:
        if tool_name.startswith(FORBIDDEN_TOOL_PREFIXES):
            raise PolicyDenied(f"Host source/system mutation is prohibited: {tool_name}")
        if tool_name not in role_grants or tool_name not in task_grants:
            raise PolicyDenied(f"Tool '{tool_name}' is not granted to both role and task")
        try:
            return self._tools[tool_name]
        except KeyError as exc:
            raise PolicyDenied(f"Tool '{tool_name}' is not registered") from exc
