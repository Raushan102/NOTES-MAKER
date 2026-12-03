"""Bubble sort tracer: an array of 6 numbers, with compare steps, swap steps
and the early stop when a pass makes no swap."""

from __future__ import annotations

from typing import Any

from app.tracers.base import (
    Step,
    TracedProgram,
    array_view,
    check_inputs,
    int_list,
    make_step,
)

TITLE = "Bubble Sort"
DEFAULT_INPUTS: dict[str, Any] = {"arr": [5, 1, 4, 2, 8, 3]}


def bubble_sort(arr):
    n = len(arr)
    for pass_no in range(n - 1):
        swapped = False
        for j in range(n - 1 - pass_no):
            if arr[j] > arr[j + 1]:
                arr[j], arr[j + 1] = arr[j + 1], arr[j]
                swapped = True
        if not swapped:
            break
    return arr


def _sorted_from(n: int, pass_no: int) -> int | None:
    """Index where the part that is already in its final place starts."""
    return n - pass_no if pass_no > 0 else None


def _length(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr = v["arr"]
    n = len(arr)
    return make_step(
        vars={"n": n},
        view=array_view(arr),
        fact=f"n = len(arr) = {n}, so there are {n} numbers to sort.",
    )


def _pass_start(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, n, pass_no = v["arr"], v["n"], v["pass_no"]
    if pass_no == 0:
        fact = f"Pass 1 starts, and it compares the first {n - 1} neighbouring pairs."
    else:
        settled = "number is" if pass_no == 1 else "numbers are"
        fact = (
            f"Pass {pass_no + 1} starts. The last {pass_no} {settled} already in place, "
            f"so only {n - 1 - pass_no} pairs are compared."
        )
    return make_step(
        vars={"n": n, "pass_no": pass_no},
        view=array_view(arr, sorted_from=_sorted_from(n, pass_no)),
        fact=fact,
    )


def _compare(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, n, pass_no, j = v["arr"], v["n"], v["pass_no"], v["j"]
    left, right = arr[j], arr[j + 1]
    if left > right:
        fact = (
            f"arr[{j}] = {left} is greater than arr[{j + 1}] = {right}, "
            "so the pair is out of order and will be swapped."
        )
    else:
        fact = (
            f"arr[{j}] = {left} is not greater than arr[{j + 1}] = {right}, "
            "so the pair stays as it is."
        )
    return make_step(
        vars={"n": n, "pass_no": pass_no, "j": j},
        view=array_view(
            arr,
            marks={"j": j, "j+1": j + 1},
            compared=(j, j + 1),
            sorted_from=_sorted_from(n, pass_no),
        ),
        fact=fact,
    )


def _swap(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, n, pass_no, j = v["arr"], v["n"], v["pass_no"], v["j"]
    after = list(arr)
    after[j], after[j + 1] = after[j + 1], after[j]
    return make_step(
        vars={"n": n, "pass_no": pass_no, "j": j, "swapped": True},
        view=array_view(
            after,
            marks={"j": j, "j+1": j + 1},
            swapped=(j, j + 1),
            sorted_from=_sorted_from(n, pass_no),
        ),
        fact=f"Swap arr[{j}] and arr[{j + 1}], and the array becomes {after}.",
    )


def _pass_end(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, n, pass_no, swapped = v["arr"], v["n"], v["pass_no"], v["swapped"]
    if not swapped:
        fact = (
            f"Pass {pass_no + 1} made no swap, so the array is already sorted "
            "and the loop stops early."
        )
    else:
        fact = f"Pass {pass_no + 1} made at least one swap, so another pass is needed."
    return make_step(
        vars={"n": n, "pass_no": pass_no, "swapped": swapped},
        view=array_view(arr, sorted_from=n - pass_no - 1),
        fact=fact,
    )


def _done(v: dict[str, Any], _s: dict[str, Any]) -> Step:
    arr, n = v["arr"], v["n"]
    return make_step(
        vars={"n": n},
        view=array_view(arr, sorted_from=0),
        fact=f"The array is sorted: {arr}.",
    )


_PROGRAM = TracedProgram(
    [bubble_sort],
    {
        ("bubble_sort", "n = len(arr)"): _length,
        # The pass step sits on the first line of the loop body: on the `for`
        # line itself the loop variable is not assigned yet.
        ("bubble_sort", "swapped = False"): _pass_start,
        ("bubble_sort", "if arr[j] > arr[j + 1]:"): _compare,
        ("bubble_sort", "arr[j], arr[j + 1] = arr[j + 1], arr[j]"): _swap,
        ("bubble_sort", "if not swapped:"): _pass_end,
        ("bubble_sort", "return arr"): _done,
    },
)

CODE: list[str] = _PROGRAM.code


def run(**inputs: Any) -> tuple[Any, list[Step]]:
    """Run the algorithm on the given inputs. Returns (sorted array, steps)."""
    check_inputs(inputs, ("arr",))
    arr = int_list(inputs.get("arr", DEFAULT_INPUTS["arr"]), name="arr", min_len=2, max_len=6)
    return _PROGRAM.run(lambda: bubble_sort(arr))


def trace(**inputs: Any) -> list[Step]:
    """Return the recorded steps for the given inputs."""
    return run(**inputs)[1]
