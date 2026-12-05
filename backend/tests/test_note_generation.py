"""Tests for subject-agnostic private-note content generation."""

from __future__ import annotations

import asyncio

import pytest

from app.errors import AIValidationError
from app.services.note_generation import generate_topic_content
from tests.fakes import FakeLLM, make_question


def test_generates_notes_and_quiz_for_the_supplied_subject(monkeypatch):
    from app.llm import factory

    fake = FakeLLM()
    fake.answer("NoteGenerationNotes", {
        "title": "Introduction to ERP",
        "sections": [
            {"heading": f"Section {index}", "body": "This section explains the concept in clear detail for a beginner.", "example": "A business example."}
            for index in range(1, 4)
        ],
        "key_points": ["ERP connects business processes.", "Shared data reduces duplication.", "Modules support departments."],
    })
    fake.answer("QuestionSet", {
        "questions": [make_question(f"ERP question number {index}?", index % 4) for index in range(5)]
    })
    fake.answer("NoteGenerationReview", {
        "notes_ok": True, "questions_ok": True, "issues": []
    })
    monkeypatch.setattr(factory, "get_llm", lambda role, model=None: fake)

    context = {
        "note_title": "Management Information Systems",
        "subject": "ERP",
        "language": "English",
        "unit_title": "Enterprise Systems",
        "topic_title": "Introduction to ERP",
        "topic_path": ["Enterprise Systems", "Introduction to ERP"],
        "learner_level": "beginner",
        "instructions": {"style": "simple explanations with business examples"},
    }
    content, models = asyncio.run(generate_topic_content(context))

    assert content.notes.title == "Introduction to ERP"
    assert len(content.notes.sections) == 3
    assert len(content.questions.questions) == 5
    assert content.quality_check.notes_ok is True
    assert set(models) == {"notes", "quiz", "review"}
    assert fake.calls_for("NoteGenerationNotes") == 1
    assert fake.calls_for("QuestionSet") == 1
    assert fake.calls_for("AnswerCheckOutput") == 1
    assert fake.calls_for("NoteGenerationReview") == 1

    note_prompt = str(fake.calls[0]["messages"][0].content).lower()
    assert "never assume the subject is computer science" in note_prompt
    assert "data structures" not in note_prompt
    supplied_context = str(fake.calls[0]["messages"][1].content)
    assert '"subject": "ERP"' in supplied_context
    assert '"language": "English"' in supplied_context


def test_rejects_quiz_that_fails_independent_answer_check(monkeypatch):
    from app.llm import factory

    fake = FakeLLM()
    fake.answer("NoteGenerationNotes", {
        "title": "Basic Accounting",
        "sections": [
            {"heading": f"Section {index}", "body": "This section explains the accounting idea in clear detail.", "example": None}
            for index in range(1, 4)
        ],
        "key_points": ["Assets are resources.", "Liabilities are obligations.", "Equity is the residual interest."],
    })
    fake.answer("QuestionSet", {
        "questions": [make_question(f"Accounting question number {index}?", index % 4) for index in range(5)]
    })
    fake.answer("AnswerCheckOutput", [0])
    monkeypatch.setattr(factory, "get_llm", lambda role, model=None: fake)

    with pytest.raises(AIValidationError, match="independent answer check"):
        asyncio.run(generate_topic_content({
            "subject": "Accounting",
            "language": "English",
            "topic_title": "Basic Accounting",
            "instructions": {},
        }))
