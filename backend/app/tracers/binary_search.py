"""Binary search tracer: a sorted array of 10 numbers, target present or missing."""

from __future__ import annotations

from typing import Any

from app.tracers.base import (
    Step,
    TracedProgram,
    TracerError,
    array_view,
    check_inputs,
    int_list,
    make_step,
    whole_number,
)

TITLE = "Binary Search"
DEFAULT_INPUTS: dict[str, Any] = {"arr": [2, 5, 8, 12, 16, 23, 38, 56, 72, 91], "target": 23}
MISSING_TARGET = 20


def binary_search(arr, target):
    low = 0
    high = len(arr) - 1
    while low <= high:
        mid = (low + high) // 2
        if arr[mid] == target:
            return mid
        if arr[mid] < target:
            low = mid + 1
        else:
            high = mid - 1
    return -1


def _outside(low: int, high: int, size: int) -> list[int]:
    return [index for index in range(size) if index < low or index > high]


def _low_start(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target = v["arr"], v["target"]
    return make_step(
        vars={"target": target, "low": 0},
        view=array_view(arr, marks={"low": 0}),
        fact="low starts at 0, the first index of the array.",
    )


def _high_start(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low = v["arr"], v["target"], v["low"]
    high = len(arr) - 1
    return make_step(
        vars={"target": target, "low": low, "high": high},
        view=array_view(arr, marks={"low": low, "high": high}),
        fact=f"high = len(arr) - 1 = {high}, the last index of the array.",
    )


def _loop_check(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high = v["arr"], v["target"], v["low"], v["high"]
    if low <= high:
        fact = (
            f"low {low} is not greater than high {high}, "
            f"so indexes {low} to {high} are still to be checked."
        )
    else:
        fact = f"low {low} is greater than high {high}, so the search range is empty."
    return make_step(
        vars={"target": target, "low": low, "high": high},
        view=array_view(arr, marks={"low": low, "high": high}, dim=_outside(low, high, len(arr))),
        fact=fact,
    )


def _mid(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high = v["arr"], v["target"], v["low"], v["high"]
    mid = (low + high) // 2
    return make_step(
        vars={"target": target, "low": low, "high": high, "mid": mid},
        view=array_view(
            arr,
            marks={"low": low, "mid": mid, "high": high},
            dim=_outside(low, high, len(arr)),
        ),
        fact=f"mid = (low + high) // 2 = ({low} + {high}) // 2 = {mid}.",
    )


def _equal(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high, mid = v["arr"], v["target"], v["low"], v["high"], v["mid"]
    value = arr[mid]
    if value == target:
        fact = f"arr[{mid}] = {value} is equal to target {target}."
    else:
        fact = f"arr[{mid}] = {value} is not equal to target {target}."
    return make_step(
        vars={"target": target, "low": low, "high": high, "mid": mid},
        view=array_view(
            arr,
            marks={"low": low, "mid": mid, "high": high},
            dim=_outside(low, high, len(arr)),
        ),
        fact=fact,
    )


def _found(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high, mid = v["arr"], v["target"], v["low"], v["high"], v["mid"]
    return make_step(
        vars={"target": target, "low": low, "high": high, "mid": mid},
        view=array_view(
            arr,
            marks={"low": low, "mid": mid, "high": high},
            dim=[index for index in range(len(arr)) if index != mid],
            found=mid,
        ),
        fact=f"Target {target} is found at index {mid}, so the function returns {mid}.",
    )


def _less(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high, mid = v["arr"], v["target"], v["low"], v["high"], v["mid"]
    value = arr[mid]
    if value < target:
        fact = (
            f"arr[{mid}] = {value} is less than target {target}, "
            "so the target can only be on the right."
        )
    else:
        fact = (
            f"arr[{mid}] = {value} is greater than target {target}, "
            "so the target can only be on the left."
        )
    return make_step(
        vars={"target": target, "low": low, "high": high, "mid": mid},
        view=array_view(
            arr,
            marks={"low": low, "mid": mid, "high": high},
            dim=_outside(low, high, len(arr)),
        ),
        fact=fact,
    )


def _move_low(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, high, mid = v["arr"], v["target"], v["high"], v["mid"]
    low = mid + 1
    return make_step(
        vars={"target": target, "low": low, "high": high},
        view=array_view(arr, marks={"low": low, "high": high}, dim=_outside(low, high, len(arr))),
        fact=f"low moves to mid + 1 = {low}, so every index below {low} is dropped.",
    )


def _move_high(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, mid = v["arr"], v["target"], v["low"], v["mid"]
    high = mid - 1
    return make_step(
        vars={"target": target, "low": low, "high": high},
        view=array_view(arr, marks={"low": low, "high": high}, dim=_outside(low, high, len(arr))),
        fact=f"high moves to mid - 1 = {high}, so every index above {high} is dropped.",
    )


def _not_found(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, target, low, high = v["arr"], v["target"], v["low"], v["high"]
    return make_step(
        vars={"target": target, "low": low, "high": high},
        view=array_view(arr, marks={"low": low, "high": high}, dim=range(len(arr))),
        fact=f"Target {target} is not in the array, so the function returns -1.",
    )


_PROGRAM = TracedProgram(
    [binary_search],
    {
        ("binary_search", "low = 0"): _low_start,
        ("binary_search", "high = len(arr) - 1"): _high_start,
        ("binary_search", "while low <= high:"): _loop_check,
        ("binary_search", "mid = (low + high) // 2"): _mid,
        ("binary_search", "if arr[mid] == target:"): _equal,
        ("binary_search", "return mid"): _found,
        ("binary_search", "if arr[mid] < target:"): _less,
        ("binary_search", "low = mid + 1"): _move_low,
        ("binary_search", "high = mid - 1"): _move_high,
        ("binary_search", "return -1"): _not_found,
    },
)

CODE: list[str] = _PROGRAM.code


def run(**inputs: Any) -> tuple[Any, list[Step]]:
    """Run the algorithm on the given inputs. Returns (result, steps)."""
    check_inputs(inputs, ("arr", "target"))
    arr = int_list(inputs.get("arr", DEFAULT_INPUTS["arr"]), name="arr", min_len=2, max_len=12)
    target = whole_number(inputs.get("target", DEFAULT_INPUTS["target"]), name="target")
    if any(arr[i] > arr[i + 1] for i in range(len(arr) - 1)):
        raise TracerError("binary search needs the array sorted in ascending order")
    return _PROGRAM.run(lambda: binary_search(arr, target))


def trace(**inputs: Any) -> list[Step]:
    """Return the recorded steps for the given inputs."""
    return run(**inputs)[1]
