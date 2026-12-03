"""Tracer base: run a real Python function and record the lines it executes.

The code shown to the student (`CODE`) is the real source of the traced
function, read with `inspect.getsource`. The line number of every step is the
line the Python interpreter is executing at that moment, reported by
`sys.settrace`. Because both come from the same function, the steps and the
shown code cannot drift apart.

Only code that lives in this package is ever executed, and tracer inputs are
restricted to whole numbers. Nothing that came from an AI or from a user is
run.
"""

from __future__ import annotations

import inspect
import sys
import textwrap
from collections.abc import Callable, Iterable, Sequence
from typing import Any

MAX_STEPS = 60

Step = dict[str, Any]
Explainer = Callable[[dict[str, Any], dict[str, Any]], Step | None]


class TracerError(RuntimeError):
    """Raised when a trace cannot be produced safely."""


def whole_number(value: Any, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TracerError(f"{name} must be a whole number")
    return int(value)


def int_list(values: Any, *, name: str, min_len: int, max_len: int) -> list[int]:
    if not isinstance(values, (list, tuple)):
        raise TracerError(f"{name} must be a list of whole numbers")
    if not (min_len <= len(values) <= max_len):
        raise TracerError(f"{name} must hold between {min_len} and {max_len} numbers")
    return [whole_number(value, name=f"{name} item") for value in values]


def check_inputs(inputs: dict[str, Any], allowed: Iterable[str]) -> None:
    """Refuse anything but the declared inputs (for example a stray `code=`)."""
    unknown = sorted(set(inputs) - set(allowed))
    if unknown:
        raise TracerError(f"unknown tracer input(s): {', '.join(unknown)}")


def make_step(*, vars: dict[str, Any], view: dict[str, Any], fact: str) -> Step:
    """Build one step. The runner adds the line number."""
    return {"vars": vars, "view": view, "fact": fact}


def array_view(
    values: Sequence[int],
    *,
    marks: dict[str, int] | None = None,
    dim: Iterable[int] | None = None,
    found: int | None = None,
    swapped: tuple[int, int] | None = None,
    compared: tuple[int, int] | None = None,
    sorted_from: int | None = None,
) -> dict[str, Any]:
    return {
        "type": "array",
        "values": list(values),
        "marks": dict(marks or {}),
        "dim": list(dim or []),
        "found": found,
        "swapped": list(swapped) if swapped is not None else None,
        "compared": list(compared) if compared is not None else None,
        "sorted_from": sorted_from,
    }


def tree_view(
    nodes: Sequence[dict[str, Any]],
    *,
    current: int | None = None,
    visited: Sequence[int] | None = None,
    inserting: int | None = None,
    output: Sequence[int] | None = None,
) -> dict[str, Any]:
    return {
        "type": "tree",
        "nodes": [dict(node) for node in nodes],
        "current": current,
        "visited": list(visited or []),
        "inserting": inserting,
        "output": list(output or []),
    }


class TracedProgram:
    """A group of functions that are shown as one block of code and traced.

    `explainers` maps (function name, stripped source line) to a function that
    turns the live local variables into a step, or returns None to stay quiet.
    """

    def __init__(
        self,
        functions: Sequence[Callable[..., Any]],
        explainers: dict[tuple[str, str], Explainer],
        *,
        on_call: Callable[[str, int, dict[str, Any], dict[str, Any]], None] | None = None,
        on_return: Callable[[str, int, dict[str, Any], dict[str, Any], Any], Step | None] | None = None,
    ) -> None:
        self.code: list[str] = []
        self._frames: dict[Any, tuple[str, int, int]] = {}
        self._ranges: dict[str, tuple[int, int]] = {}
        for func in functions:
            source_lines, first_line = inspect.getsourcelines(func)
            lines = textwrap.dedent("".join(source_lines)).splitlines()
            if self.code:
                self.code.extend(["", ""])
            offset = len(self.code) + 1
            self.code.extend(lines)
            self._frames[func.__code__] = (func.__name__, first_line, offset)
            self._ranges[func.__name__] = (offset, offset + len(lines) - 1)
        self._explainers = dict(explainers)
        self._on_call = on_call
        self._on_return = on_return
        self._check_explainers()

    def _check_explainers(self) -> None:
        """An explainer that no longer matches the code would silently drop steps."""
        for name, source in self._explainers:
            start, end = self._ranges.get(name, (0, -1))
            sources = {line.strip() for line in self.code[start - 1 : end]}
            if source not in sources:
                raise TracerError(f"explainer for {name!r} does not match any line: {source!r}")

    def line_of(self, name: str, source: str) -> int:
        """The CODE line number of a statement (used by tests and debuggers)."""
        start, end = self._ranges[name]
        for number in range(start, end + 1):
            if self.code[number - 1].strip() == source:
                return number
        raise TracerError(f"no line {source!r} in {name!r}")

    def run(self, call: Callable[[], Any], state: dict[str, Any] | None = None) -> tuple[Any, list[Step]]:
        """Run `call()` under the tracer. Returns (result of call, steps)."""
        steps: list[Step] = []
        if state is None:
            state = {}

        def add(line: int, produced: Step) -> None:
            steps.append({"line": line, **produced})
            if len(steps) > MAX_STEPS:
                raise TracerError(f"trace is longer than {MAX_STEPS} steps")

        def local_trace(frame: Any, event: str, arg: Any) -> Any:
            info = self._frames.get(frame.f_code)
            if info is None:
                return None
            name, first_line, offset = info
            line = frame.f_lineno - first_line + offset
            if not 1 <= line <= len(self.code):  # pragma: no cover - defensive
                raise TracerError(f"traced line {line} is outside the shown code")
            live = dict(frame.f_locals)
            if event == "line":
                explainer = self._explainers.get((name, self.code[line - 1].strip()))
                if explainer is not None:
                    produced = explainer(live, state)
                    if produced is not None:
                        add(line, produced)
            elif event == "call" and self._on_call is not None:
                self._on_call(name, line, live, state)
            elif event == "return" and self._on_return is not None:
                produced = self._on_return(name, line, live, state, arg)
                if produced is not None:
                    add(line, produced)
            return local_trace

        previous = sys.gettrace()
        sys.settrace(local_trace)
        try:
            result = call()
        finally:
            sys.settrace(previous)
        return result, steps
