"""Registry of the available tracers, keyed by `tracer_key`."""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Any

from app.tracers import binary_search, bst, bubble_sort, linear_search
from app.tracers.base import Step


@dataclass(frozen=True)
class Tracer:
    key: str
    title: str
    module: ModuleType

    @property
    def code(self) -> list[str]:
        return list(self.module.CODE)

    @property
    def default_inputs(self) -> dict[str, Any]:
        return dict(self.module.DEFAULT_INPUTS)

    def run(self, **inputs: Any) -> tuple[Any, list[Step]]:
        """Run the tracer. Returns (final result, steps)."""
        return self.module.run(**inputs)

    def trace(self, **inputs: Any) -> list[Step]:
        return self.module.trace(**inputs)


TRACERS: dict[str, Tracer] = {
    "binary-search": Tracer("binary-search", binary_search.TITLE, binary_search),
    "linear-search": Tracer("linear-search", linear_search.TITLE, linear_search),
    "bubble-sort": Tracer("bubble-sort", bubble_sort.TITLE, bubble_sort),
    "bst-insert-traversal": Tracer("bst-insert-traversal", bst.TITLE, bst),
}


def get_tracer(key: str | None) -> Tracer | None:
    """Return the tracer for a key, or None when the topic has no animation."""
    if not key:
        return None
    return TRACERS.get(key)


def tracer_keys() -> list[str]:
    return sorted(TRACERS)
