"""Trusted agent role registry. Runtime tasks can select roles, not define code."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .tasks import Task

AgentHandler = Callable[[Task], Awaitable[Any]]


@dataclass(frozen=True)
class AgentRole:
    name: str
    description: str
    capabilities: frozenset[str]
    allowed_tools: frozenset[str]
    handler: AgentHandler
    dispatchable: bool = True


class AgentRegistry:
    def __init__(self) -> None:
        self._roles: dict[str, AgentRole] = {}

    def register(self, role: AgentRole) -> None:
        if role.name in self._roles:
            raise ValueError(f"Agent role already registered: {role.name}")
        self._roles[role.name] = role

    def get(self, name: str) -> AgentRole:
        try:
            return self._roles[name]
        except KeyError as exc:
            raise KeyError(f"Unknown agent role: {name}") from exc

    def list_roles(self) -> tuple[AgentRole, ...]:
        return tuple(self._roles.values())
