"""Schemas for the animated trace lesson."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NARRATION_MIN = 5
NARRATION_MAX = 220
MAX_STEPS = 60

Scalar = int | float | str | bool | None

# Characters that mean "this is not plain text": markdown fences, bullets, line breaks.
_MARKDOWN = re.compile(r"[`\n\r]|\*\*|^\s*#|^\s*[-*]\s", re.MULTILINE)
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def check_plain_text(value: str) -> str:
    """Narration must be one short piece of plain text."""
    if not isinstance(value, str):
        raise ValueError("narration must be text")
    text = value.strip()
    if not text:
        raise ValueError("narration must not be empty")
    if _MARKDOWN.search(text):
        raise ValueError("narration must be plain text (no markdown, code or line breaks)")
    return text


def _check_narration(value: str) -> str:
    text = check_plain_text(value)
    if not (NARRATION_MIN <= len(text) <= NARRATION_MAX):
        raise ValueError(
            f"narration must be between {NARRATION_MIN} and {NARRATION_MAX} characters, got {len(text)}"
        )
    return text


class ArrayView(BaseModel):
    """What to draw for an array: values, named markers, faded indexes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["array"] = "array"
    values: list[int]
    marks: dict[str, int] = Field(default_factory=dict)
    dim: list[int] = Field(default_factory=list)
    found: int | None = None
    swapped: tuple[int, int] | None = None
    compared: tuple[int, int] | None = None
    sorted_from: int | None = None

    @model_validator(mode="after")
    def _indexes_in_range(self) -> "ArrayView":
        size = len(self.values)

        def inside(index: int) -> bool:
            return 0 <= index < size

        if not all(inside(i) for i in self.marks.values()):
            raise ValueError("marks must point to an index of the array")
        if not all(inside(i) for i in self.dim):
            raise ValueError("dim must list indexes of the array")
        if self.found is not None and not inside(self.found):
            raise ValueError("found must be an index of the array or null")
        for pair_name in ("swapped", "compared"):
            pair = getattr(self, pair_name)
            if pair is not None and not all(inside(i) for i in pair):
                raise ValueError(f"{pair_name} must be a pair of indexes of the array or null")
        if self.sorted_from is not None and not (0 <= self.sorted_from <= size):
            raise ValueError("sorted_from must be between 0 and the array length, or null")
        return self


class TreeNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    value: int
    left: int | None = None
    right: int | None = None


class TreeView(BaseModel):
    """What to draw for a tree."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["tree"] = "tree"
    nodes: list[TreeNode] = Field(default_factory=list)
    current: int | None = None
    visited: list[int] = Field(default_factory=list)
    inserting: int | None = None
    output: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ids_exist(self) -> "TreeView":
        ids = {node.id for node in self.nodes}
        if len(ids) != len(self.nodes):
            raise ValueError("node ids must be unique")
        if self.current is not None and self.current not in ids:
            raise ValueError("current must be a node id or null")
        if not set(self.visited) <= ids:
            raise ValueError("visited must list node ids")
        for node in self.nodes:
            for child in (node.left, node.right):
                if child is not None and child not in ids:
                    raise ValueError("child ids must exist in nodes")
        return self


class TraceStep(BaseModel):
    """One recorded step of a tracer run."""

    model_config = ConfigDict(extra="forbid")

    line: int = Field(ge=1)
    vars: dict[str, Scalar | list[Scalar]] = Field(default_factory=dict)
    view: ArrayView | TreeView = Field(discriminator="type")
    fact: str = Field(min_length=1, max_length=300)
    narration: str | None = None

    @field_validator("narration")
    @classmethod
    def _narration_is_plain(cls, value: str | None) -> str | None:
        return None if value is None else _check_narration(value)


class TraceLesson(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    code: list[str] = Field(min_length=1)
    steps: list[TraceStep] = Field(min_length=1, max_length=MAX_STEPS)

    @model_validator(mode="after")
    def _lines_and_narration(self) -> "TraceLesson":
        for step in self.steps:
            if step.line > len(self.code):
                raise ValueError(f"step line {step.line} is outside the code ({len(self.code)} lines)")
        narrated = [step.narration is not None for step in self.steps]
        if any(narrated) and not all(narrated):
            raise ValueError("every step must have a narration, or none of them")
        return self


class NarrationOutput(BaseModel):
    """What the AI returns for the narration step: one sentence per tracer step."""

    model_config = ConfigDict(extra="forbid")

    narrations: list[str] = Field(min_length=1, max_length=MAX_STEPS)

    @field_validator("narrations")
    @classmethod
    def _each_is_plain(cls, value: list[str]) -> list[str]:
        return [_check_narration(item) for item in value]


def validate_narration(narrations: list[str], step_count: int) -> list[str]:
    """Check that the narration list lines up with the tracer steps.

    Raises ValueError with a message that can be sent back to the model.
    """
    if len(narrations) != step_count:
        raise ValueError(
            f"there are {step_count} steps, so exactly {step_count} narrations are needed, "
            f"but {len(narrations)} were given"
        )
    return [_check_narration(item) for item in narrations]


def _canonical_number(token: str) -> str:
    try:
        number = float(token)
    except ValueError:
        return token
    return str(int(number)) if number.is_integer() else str(number)


def _numbers_in(value: Any) -> set[str]:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return {_canonical_number(token) for token in _NUMBER.findall(text)}


def numbers_not_in_step(narration: str, step: TraceStep | dict[str, Any]) -> set[str]:
    """Numbers the narration mentions that the step itself does not show.

    A number "shows" in a step if it appears in its vars, its view or its fact.
    """
    if isinstance(step, TraceStep):
        step = step.model_dump()
    allowed = _numbers_in({"vars": step.get("vars", {}), "view": step.get("view", {}), "fact": step.get("fact", "")})
    return _numbers_in(narration) - allowed
