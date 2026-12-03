"""Tracers: real execution, correct line numbers, stable views."""

from __future__ import annotations

import pytest

from app.tracers import registry
from app.tracers.base import MAX_STEPS, TracerError

ARRAY_KEYS = {"type", "values", "marks", "dim", "found", "swapped", "compared", "sorted_from"}
TREE_KEYS = {"type", "nodes", "current", "visited", "inserting", "output"}
KEYS = ["binary-search", "linear-search", "bubble-sort", "bst-insert-traversal"]


def check_step(step: dict, code: list[str]) -> None:
    assert set(step) == {"line", "vars", "view", "fact"}
    assert isinstance(step["line"], int)
    assert isinstance(step["vars"], dict)
    assert isinstance(step["fact"], str) and step["fact"]
    source = code[step["line"] - 1].strip()
    assert source and not source.startswith("#"), "a step must point at a real line of the code"
    view = step["view"]
    if view["type"] == "array":
        assert set(view) == ARRAY_KEYS
        size = len(view["values"])
        assert all(0 <= index < size for index in view["marks"].values())
        assert all(0 <= index < size for index in view["dim"])
        if view["found"] is not None:
            assert 0 <= view["found"] < size
        for pair_name in ("swapped", "compared"):
            pair = view[pair_name]
            if pair is not None:
                assert len(pair) == 2 and all(0 <= index < size for index in pair)
    else:
        assert view["type"] == "tree"
        assert set(view) == TREE_KEYS
        ids = [node["id"] for node in view["nodes"]]
        assert len(set(ids)) == len(ids)
        for node in view["nodes"]:
            assert set(node) == {"id", "value", "left", "right"}
            for child in (node["left"], node["right"]):
                assert child is None or child in ids


def test_registry_lists_the_four_tracers() -> None:
    assert sorted(registry.tracer_keys()) == sorted(KEYS)
    for key in KEYS:
        tracer = registry.get_tracer(key)
        assert tracer is not None and tracer.key == key
        assert tracer.title and tracer.code and tracer.default_inputs
    assert registry.get_tracer("quicksort") is None
    assert registry.get_tracer(None) is None


@pytest.mark.parametrize("key", KEYS)
def test_default_trace_is_sane(key: str) -> None:
    tracer = registry.get_tracer(key)
    steps = tracer.trace(**tracer.default_inputs)
    assert 3 <= len(steps) <= MAX_STEPS
    for step in steps:
        check_step(step, tracer.code)


def test_binary_search_found_and_missing() -> None:
    tracer = registry.get_tracer("binary-search")
    arr = [2, 5, 8, 12, 16, 23, 38, 56, 72, 91]

    result, steps = tracer.run(arr=arr, target=23)
    assert result == 5
    assert steps[-1]["view"]["found"] == 5
    assert steps[-1]["fact"].startswith("Target 23 is found at index 5")
    assert steps[-1]["vars"]["low"] == steps[-1]["vars"]["mid"] == 5
    assert steps[-1]["view"]["marks"] == {"low": 5, "mid": 5, "high": 6}

    result, steps = tracer.run(arr=arr, target=7)
    assert result == -1
    assert steps[-1]["view"]["found"] is None
    assert steps[-1]["vars"]["low"] > steps[-1]["vars"]["high"]
    assert steps[-1]["view"]["dim"] == list(range(len(arr)))  # every item faded: the search is over


def test_binary_search_result_matches_python() -> None:
    tracer = registry.get_tracer("binary-search")
    arr = [3, 8, 12, 20, 31, 44, 55]
    for target in arr + [1, 13, 99]:
        result, _ = tracer.run(arr=arr, target=target)
        assert result == (arr.index(target) if target in arr else -1)


def test_linear_search_steps_once_per_item() -> None:
    tracer = registry.get_tracer("linear-search")
    steps = tracer.trace(**tracer.default_inputs)
    assert len(steps) == 5  # 4 misses and 1 hit
    assert [step["view"]["found"] for step in steps] == [None, None, None, None, 3]
    assert [step["vars"]["i"] for step in steps] == [0, 1, 2, 3, 3]

    assert tracer.run(arr=[9, 4, 7], target=4)[0] == 1
    result, steps = tracer.run(arr=[9, 4, 7], target=5)
    assert result == -1
    assert len(steps) == 4


def test_bubble_sort_swaps_compares_and_stops_early() -> None:
    tracer = registry.get_tracer("bubble-sort")
    result, steps = tracer.run(arr=[5, 1, 4, 2, 8])
    assert result == [1, 2, 4, 5, 8]
    assert any(step["view"]["swapped"] for step in steps)
    assert any(step["view"]["compared"] for step in steps)
    assert steps[-1]["view"]["sorted_from"] == 0
    assert steps[-1]["view"]["values"] == result

    # Already sorted: one pass without swaps, then the early stop.
    _, sorted_steps = tracer.run(arr=[1, 2, 3, 4])
    assert not any(step["view"]["swapped"] for step in sorted_steps)
    assert len(sorted_steps) < len(steps)


def test_bst_insert_path_and_inorder() -> None:
    tracer = registry.get_tracer("bst-insert-traversal")
    result, steps = tracer.run(values=[50, 30, 70, 20, 40, 60, 80])
    assert result == [20, 30, 40, 50, 60, 70, 80]
    assert any(step["view"]["inserting"] is not None for step in steps)
    assert steps[-1]["view"]["output"] == result
    last = steps[-1]["view"]
    assert [node["value"] for node in last["nodes"]] == [50, 30, 70, 20, 40, 60, 80]
    root, left, right = last["nodes"][:3]
    assert root["left"] == left["id"] and root["right"] == right["id"]
    assert left["value"] == 30 and right["value"] == 70


def test_tracers_reject_bad_input() -> None:
    with pytest.raises(TracerError):
        registry.get_tracer("binary-search").trace(arr=[3, 1, 2], target=1)  # not sorted
    with pytest.raises(TracerError):
        registry.get_tracer("bubble-sort").trace(arr=[1, "x"])
    with pytest.raises(TracerError):
        registry.get_tracer("bst-insert-traversal").trace(values=[1, 1])
    with pytest.raises(TracerError):
        registry.get_tracer("linear-search").trace(arr=[1, 2], code="print(1)")
    with pytest.raises(TracerError):
        registry.get_tracer("bubble-sort").trace(arr=list(range(9)))  # too long
    with pytest.raises(TracerError):
        registry.get_tracer("binary-search").trace(arr=[1, 2], target="x")
