"""Schemas: narration rules, lesson rules, question set size."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.lesson import TraceLesson, numbers_not_in_step, validate_narration
from app.schemas.quiz import QuestionSet
from app.schemas.topics import SyllabusRequest
from tests.fakes import make_question

STEP = {
    "line": 3,
    "vars": {"low": 0, "high": 9, "mid": 4},
    "view": {"type": "array", "values": [2, 4, 6, 8, 16, 18, 20, 22, 24, 26]},
    "fact": "mid = (0 + 9) // 2 = 4, so the middle value is 16.",
}


def test_narration_length_bounds() -> None:
    assert validate_narration(["a" * 5, "b" * 220], 2) == ["a" * 5, "b" * 220]
    with pytest.raises(ValueError):
        validate_narration(["four"], 1)
    with pytest.raises(ValueError):
        validate_narration(["x" * 221], 1)
    with pytest.raises(ValueError):
        validate_narration(["fine text", ""], 2)
    with pytest.raises(ValueError):
        validate_narration(["only one"], 2)
    with pytest.raises(ValueError):
        validate_narration(["plain", 42], 2)  # type: ignore[list-item]
    with pytest.raises(ValueError):
        validate_narration(["**bold** text"], 1)
    with pytest.raises(ValueError):
        validate_narration(["line one\nline two"], 1)


def test_numbers_not_in_step() -> None:
    assert numbers_not_in_step("mid is 4 and high is 9.", STEP) == set()
    assert numbers_not_in_step("It compares 16 with 23.", STEP) == {"23"}
    assert numbers_not_in_step("No digits here.", STEP) == set()
    assert numbers_not_in_step("Step 12 of the lesson.", STEP) == {"12"}


def test_lesson_needs_narration_for_every_step() -> None:
    steps = [dict(STEP), dict(STEP, line=4)]
    TraceLesson.model_validate({"title": "T", "code": ["a", "b", "c", "d"], "steps": steps})
    narrated = [dict(STEP, narration="First, we set low to 0."), dict(STEP, line=4, narration="Next, high becomes 9.")]
    TraceLesson.model_validate({"title": "T", "code": ["a", "b", "c", "d"], "steps": narrated})
    with pytest.raises(ValidationError):  # one step narrated, one not
        TraceLesson.model_validate(
            {"title": "T", "code": ["a", "b", "c", "d"], "steps": [narrated[0], dict(STEP, line=4)]}
        )
    with pytest.raises(ValidationError):  # a step points outside the code
        TraceLesson.model_validate({"title": "T", "code": ["a"], "steps": narrated})
    with pytest.raises(ValidationError):  # narration that breaks the rules
        TraceLesson.model_validate(
            {"title": "T", "code": ["a", "b", "c", "d"], "steps": [dict(STEP, narration="hi"), narrated[1]]}
        )


def test_lesson_rejects_unknown_fields_from_the_ai() -> None:
    steps = [dict(STEP, line=1)]
    TraceLesson.model_validate({"title": "T", "code": ["a"], "steps": steps})
    with pytest.raises(ValidationError):
        TraceLesson.model_validate(
            {"title": "T", "code": ["a"], "steps": [dict(STEP, line=1, animation="slide")]}
        )


def test_question_set_has_five_different_questions() -> None:
    QuestionSet.model_validate({"questions": [make_question(f"Question number {index}") for index in range(5)]})
    with pytest.raises(ValidationError):
        QuestionSet.model_validate({"questions": [make_question(f"Question number {index}") for index in range(4)]})
    with pytest.raises(ValidationError):
        QuestionSet.model_validate(
            {"questions": [make_question(f"Question number {index}", correct=4) for index in range(5)]}
        )
    same_options = [make_question(f"Question number {index}") for index in range(5)]
    same_options[1]["options"][2]["text"] = same_options[1]["options"][0]["text"]
    with pytest.raises(ValidationError):
        QuestionSet.model_validate({"questions": same_options})


def test_syllabus_and_chat_limits() -> None:
    SyllabusRequest(text="x" * 20_000)
    with pytest.raises(ValidationError):
        SyllabusRequest(text="x" * 20_001)
    with pytest.raises(ValidationError):
        SyllabusRequest(text="arrays", hours_per_week=0)
