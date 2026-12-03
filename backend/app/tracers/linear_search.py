"""Linear search tracer: an unsorted array of 8 numbers."""

from __future__ import annotations

from typing import Any

from app.tracers.base import (
    Step,
    TracedProgram,
    array_view,
    check_inputs,
    int_list,
    make_step,
    whole_number,
)

TITLE = "Linear Search"
DEFAULT_INPUTS: dict[str, Any] = {"arr": [14, 3, 27, 9, 31, 6, 18, 22], "target": 9}


def linear_search(arr, target):
    for i in range(len(arr)):
        if arr[i] == target:
            return i
    return -1


def _compare(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    """One step per item looked at. This sits on the first line of the loop
    body, where `i` is certainly assigned (on the `for` line it is not yet)."""
    arr, target, i = v["arr"], v["target"], v["i"]
    if arr[i] == target:
        fact = f"i = {i}, so the search looks at arr[{i}] = {arr[i]}, which is equal to target {target}."
    else:
        fact = f"i = {i}, so the search looks at arr[{i}] = {arr[i]}, which is not equal to target {target}."
    return make_step(
        vars={"target": target, "i": i},
        view=array_view(arr, marks={"i": i}, dim=range(i)),
        fact=fact,
    )


def _found(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, i = v["arr"], v["target"], v["i"]
    return make_step(
        vars={"target": target, "i": i},
        view=array_view(
            arr,
            marks={"i": i},
            dim=[index for index in range(len(arr)) if index != i],
            found=i,
        ),
        fact=f"Target {target} is found at index {i}, so the function returns {i}.",
    )


def _not_found(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target = v["arr"], v["target"]
    return make_step(
        vars={"target": target, "i": len(arr)},
        view=array_view(arr, dim=range(len(arr))),
        fact=f"Every element was checked and target {target} is not in the array, so the function returns -1.",
    )


_PROGRAM = TracedProgram(
    [linear_search],
    {
        ("linear_search", "if arr[i] == target:"): _compare,
        ("linear_search", "return i"): _found,
        ("linear_search", "return -1"): _not_found,
    },
)

CODE: list[str] = _PROGRAM.code


def run(**inputs: Any) -> tuple[Any, list[Step]]:
    """Run the algorithm on the given inputs. Returns (result, steps)."""
    check_inputs(inputs, ("arr", "target"))
    arr = int_list(inputs.get("arr", DEFAULT_INPUTS["arr"]), name="arr", min_len=1, max_len=12)
    target = whole_number(inputs.get("target", DEFAULT_INPUTS["target"]), name="target")
    return _PROGRAM.run(lambda: linear_search(arr, target))


def trace(**inputs: Any) -> list[Step]:
    """Return the recorded steps for the given inputs."""
    return run(**inputs)[1]
