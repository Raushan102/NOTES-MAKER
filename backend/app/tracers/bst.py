"""BST tracer: insert 7 values one at a time (showing the path taken), then
run an in-order traversal."""

from __future__ import annotations

from typing import Any

from app.tracers.base import (
    Step,
    TracedProgram,
    TracerError,
    check_inputs,
    int_list,
    make_step,
    tree_view,
)

TITLE = "BST Insert and In-order Traversal"
DEFAULT_INPUTS: dict[str, Any] = {"values": [50, 30, 70, 20, 40, 60, 80]}


class Node:
    __slots__ = ("value", "left", "right")

    def __init__(self, value: int) -> None:
        self.value = value
        self.left: Node | None = None
        self.right: Node | None = None


def insert(root, value):
    if root is None:
        return Node(value)
    if value < root.value:
        root.left = insert(root.left, value)
    else:
        root.right = insert(root.right, value)
    return root


def inorder(node, out):
    if node is None:
        return
    inorder(node.left, out)
    out.append(node.value)
    inorder(node.right, out)


def _path_ids(state: dict[str, Any]) -> list[int]:
    return [state["ids"][node] for node in state["path"] if node is not None]


def _compare(v: dict[str, Any], s: dict[str, Any]) -> Step:
    root, value = v["root"], v["value"]
    if value < root.value:
        fact = f"{value} is less than {root.value}, so go to the left child of {root.value}."
    elif value > root.value:
        fact = f"{value} is greater than {root.value}, so go to the right child of {root.value}."
    else:
        fact = f"{value} is equal to {root.value}, so go to the right child of {root.value}."
    return make_step(
        vars={"value": value, "root.value": root.value},
        view=tree_view(
            s["nodes"].values(),
            current=s["ids"][root],
            visited=_path_ids(s),
            inserting=value,
        ),
        fact=fact,
    )


def _on_call(name: str, _line: int, v: dict[str, Any], s: dict[str, Any]) -> None:
    if name == "insert":
        s["path"].append(v["root"])


def _on_return(name: str, _line: int, v: dict[str, Any], s: dict[str, Any], result: Any) -> Step | None:
    """When an insert call reaches an empty spot, the new node is placed there."""
    if name != "insert":
        return None
    s["path"].pop()
    if v["root"] is not None:
        return None
    node: Node = result
    node_id = len(s["nodes"])
    s["nodes"][node_id] = {"id": node_id, "value": node.value, "left": None, "right": None}
    s["ids"][node] = node_id
    parent: Node | None = s["path"][-1] if s["path"] else None
    if parent is None:
        s["root_id"] = node_id
        fact = f"The tree is empty, so {node.value} becomes the root."
    else:
        side = "left" if node.value < parent.value else "right"
        s["nodes"][s["ids"][parent]][side] = node_id
        fact = (
            f"The {side} child of {parent.value} is empty, "
            f"so {node.value} becomes the {side} child of {parent.value}."
        )
    return make_step(
        vars={"value": node.value},
        view=tree_view(
            s["nodes"].values(),
            current=node_id,
            visited=_path_ids(s),
            inserting=node.value,
        ),
        fact=fact,
    )


def _go_left(v: dict[str, Any], s: dict[str, Any]) -> Step | None:
    node, out = v["node"], v["out"]
    if node.left is None:
        return None
    return make_step(
        vars={"node.value": node.value, "out": list(out)},
        view=tree_view(
            s["nodes"].values(), current=s["ids"][node], visited=s["trail"], output=out
        ),
        fact=f"Go to the left child of {node.value}, which is {node.left.value}.",
    )


def _visit(v: dict[str, Any], s: dict[str, Any]) -> Step:
    node, out = v["node"], v["out"]
    s["trail"].append(s["ids"][node])
    output = [*out, node.value]
    if len(output) == s["total"]:
        fact = (
            f"Visit {node.value} and add it to the output, "
            f"which becomes {output} and is now in sorted order."
        )
    else:
        fact = f"Visit {node.value} and add it to the output, which becomes {output}."
    return make_step(
        vars={"node.value": node.value, "out": output},
        view=tree_view(
            s["nodes"].values(), current=s["ids"][node], visited=s["trail"], output=output
        ),
        fact=fact,
    )


def _go_right(v: dict[str, Any], s: dict[str, Any]) -> Step | None:
    node, out = v["node"], v["out"]
    if node.right is None:
        return None
    return make_step(
        vars={"node.value": node.value, "out": list(out)},
        view=tree_view(
            s["nodes"].values(), current=s["ids"][node], visited=s["trail"], output=out
        ),
        fact=f"Go to the right child of {node.value}, which is {node.right.value}.",
    )


_PROGRAM = TracedProgram(
    [insert, inorder],
    {
        ("insert", "if value < root.value:"): _compare,
        ("inorder", "inorder(node.left, out)"): _go_left,
        ("inorder", "out.append(node.value)"): _visit,
        ("inorder", "inorder(node.right, out)"): _go_right,
    },
    on_call=_on_call,
    on_return=_on_return,
)

CODE: list[str] = _PROGRAM.code


def _build(values: list[int]) -> list[int]:
    root = None
    for value in values:
        root = insert(root, value)
    out: list[int] = []
    inorder(root, out)
    return out


def run(**inputs: Any) -> tuple[Any, list[Step]]:
    """Insert the values, then traverse in order. Returns (in-order list, steps)."""
    check_inputs(inputs, ("values",))
    values = int_list(inputs.get("values", DEFAULT_INPUTS["values"]), name="values", min_len=1, max_len=7)
    if len(set(values)) != len(values):
        raise TracerError("values must be different from each other")
    state: dict[str, Any] = {
        "nodes": {},  # node id -> {id, value, left, right}
        "ids": {},  # Node object -> node id
        "root_id": None,
        "path": [],  # stack of the nodes the current insert call chain is standing on
        "trail": [],  # node ids already added to the in-order output
        "total": len(values),
    }
    return _PROGRAM.run(lambda: _build(values), state)


def trace(**inputs: Any) -> list[Step]:
    """Return the recorded steps for the given inputs."""
    return run(**inputs)[1]
