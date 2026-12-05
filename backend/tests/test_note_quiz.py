"""Tests for owner-scoped quiz attempts and server-side grading."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan

USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def quiz_client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id, "email": f"{user_id}@example.com", "role": "authenticated"
    }


def _create_quiz_topic(client: TestClient, monkeypatch) -> tuple[int, int]:
    from app.routes import note_hierarchy

    async def plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Fractions")])
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", plan)
    note = client.post("/api/notes", json={
        "title": "Mathematics",
        "note_data": {"metadata": {"subject": "Mathematics"}},
    })
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    syllabus = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Unit 1: Fractions"},
    )
    assert syllabus.status_code == 201, syllabus.text
    topic_id = syllabus.json()["units"][0]["topics"][0]["topic_id"]
    questions = [
        {
            "stem": f"Question {i}",
            "options": [
                {"text": f"Choice {j}", "misunderstanding": f"Misconception {j}" if j != 2 else None}
                for j in range(4)
            ],
            "correct_index": 2,
            "explanation": f"Explanation {i}",
            "difficulty": "easy",
        }
        for i in range(3)
    ]
    saved = client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 0,
            "content": {
                "notes": {"title": "Fractions", "sections": [], "key_points": []},
                "questions": {"questions": questions},
            },
        },
    )
    assert saved.status_code == 200, saved.text
    assert "correct_index" not in saved.text
    assert "explanation" not in saved.text
    assert "misunderstanding" not in saved.text
    return note_id, topic_id


def test_private_topic_guided_lesson_is_subject_neutral_and_hides_quiz_keys(
    quiz_client, monkeypatch
):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)
    questions = [
        {
            "stem": f"Lesson review question {index}",
            "options": [
                {
                    "text": f"Option {option}",
                    "misunderstanding": None if option == 2 else "A common misconception",
                }
                for option in range(4)
            ],
            "correct_index": 2,
            "explanation": "Option 2 is correct.",
            "difficulty": "easy",
        }
        for index in range(3)
    ]
    updated = quiz_client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 1,
            "change_source": "user",
            "change_summary": "Add lesson sections",
            "content": {
                "notes": {
                    "title": "Understanding Fractions",
                    "sections": [
                        {
                            "heading": "What is a fraction?",
                            "body": "A fraction represents part of a whole divided into equal pieces.",
                            "example": "One half means one of two equal parts.",
                        },
                        {
                            "heading": "Numerator and denominator",
                            "body": "The numerator counts selected parts and the denominator counts equal parts in total.",
                            "example": "In three fourths, three is the numerator and four is the denominator.",
                        },
                        {
                            "heading": "Compare fractions",
                            "body": "Compare fractions by using equal denominators or equivalent values.",
                            "example": "One half is greater than one third.",
                        },
                    ],
                    "key_points": ["A denominator cannot be zero.", "The numerator counts selected parts."],
                },
                "questions": {"questions": questions},
            },
        },
    )
    assert updated.status_code == 200, updated.text

    lesson = quiz_client.get(f"/api/notes/{note_id}/topics/{topic_id}/lesson")
    assert lesson.status_code == 200, lesson.text
    body = lesson.json()
    assert body["subject"] == "Mathematics"
    assert body["content_version"] == 2
    assert body["lesson"]["format"] == "guided_sections"
    assert len(body["lesson"]["steps"]) == 3
    assert body["lesson"]["steps"][0]["heading"] == "What is a fraction?"
    assert body["lesson"]["steps"][0]["example"] == "One half means one of two equal parts."
    assert len(body["lesson"]["key_points"]) == 2
    assert len(body["questions"]) == 3
    assert all(
        not ({"correct_index", "explanation", "misunderstanding"} & set(question))
        for question in body["questions"]
    )

    authenticate(USER_B)
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/lesson"
    ).status_code == 404


def test_quiz_attempt_is_server_graded_private_and_idempotent(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)
    quiz = quiz_client.get(f"/api/notes/{note_id}/topics/{topic_id}/quiz")
    assert quiz.status_code == 200
    assert "correct_index" not in quiz.text
    assert "explanation" not in quiz.text

    payload = {
        "answers": {"0": 2, "1": 1},
        "idempotency_key": "e8c4b9c1-1a27-4d51-a0b0-8dd63cda0e7a",
    }
    submitted = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json=payload,
    )
    assert submitted.status_code == 201, submitted.text
    result = submitted.json()
    assert result["score"] == 1
    assert result["total_questions"] == 3
    assert result["percentage"] == pytest.approx(33.33)
    assert result["content_version"] == 1
    assert result["performance"]["answers"] == 2
    assert result["performance"]["is_weak"] is False
    assert result["results"][0]["is_correct"] is True
    assert result["results"][0]["explanation"] == "Explanation 0"
    assert result["results"][1]["is_correct"] is False
    assert result["results"][1]["misunderstanding"] == "Misconception 1"
    assert result["results"][2]["selected_option_index"] is None
    assert result["results"][2]["is_correct"] is False

    repeated = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json=payload,
    )
    assert repeated.status_code == 201
    assert repeated.json()["id"] == result["id"]

    fetched = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts/{result['id']}"
    )
    assert fetched.status_code == 200
    assert fetched.json()["score"] == 1
    history = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts"
    )
    assert history.status_code == 200
    assert [row["id"] for row in history.json()] == [result["id"]]
    revision_history = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts?content_version=1"
    )
    assert [row["content_version"] for row in revision_history.json()] == [1]

    authenticate(USER_B)
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts/{result['id']}"
    ).status_code == 404
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts"
    ).status_code == 404
    assert quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 2}},
    ).status_code == 404


def test_quiz_attempt_rejects_unknown_question_and_option(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)

    unknown_question = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"3": 2}},
    )
    assert unknown_question.status_code == 400

    invalid_option = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 4}},
    )
    assert invalid_option.status_code == 400


def test_idempotency_key_cannot_be_reused_for_different_answers(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)
    key = "e8c4b9c1-1a27-4d51-a0b0-8dd63cda0e7a"
    first = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 2}, "idempotency_key": key},
    )
    assert first.status_code == 201
    conflict = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 1}, "idempotency_key": key},
    )
    assert conflict.status_code == 409


def test_topic_performance_is_revision_scoped_and_owner_private(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)

    weak = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 0, "1": 1, "2": 3}},
    )
    assert weak.status_code == 201, weak.text
    assert weak.json()["performance"]["answers"] == 3
    assert weak.json()["performance"]["is_weak"] is True
    assert weak.json()["performance"]["score"] == 0.0

    current = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/performance"
    )
    assert current.status_code == 200
    assert len(current.json()["performance"]) == 1
    assert current.json()["performance"][0]["content_version"] == 1
    assert current.json()["performance"][0]["is_weak"] is True

    replacement = quiz_client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 1,
            "content": {
                "notes": {"title": "Fractions updated", "sections": [], "key_points": []},
                "questions": {"questions": [
                    {
                        "stem": f"Updated question {i}",
                        "options": [{"text": f"New choice {j}", "misunderstanding": None if j == 2 else "Wrong idea"} for j in range(4)],
                        "correct_index": 2,
                        "explanation": "Choice 2 is correct.",
                        "difficulty": "easy",
                    }
                    for i in range(3)
                ]},
            },
        },
    )
    assert replacement.status_code == 200, replacement.text
    mastered = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 2, "1": 2, "2": 2}},
    )
    assert mastered.status_code == 201, mastered.text
    assert mastered.json()["content_version"] == 2
    assert mastered.json()["performance"]["score"] == 1.0
    assert mastered.json()["performance"]["is_weak"] is False

    history = quiz_client.get(f"/api/notes/{note_id}/performance")
    assert history.status_code == 200
    rows = history.json()["topics"]
    assert [row["content_version"] for row in rows] == [1, 2]
    assert rows[0]["is_weak"] is True
    assert rows[1]["score"] == 1.0

    authenticate(USER_B)
    assert quiz_client.get(f"/api/notes/{note_id}/performance").status_code == 404


def test_weak_topic_generates_revision_scoped_remedial_content_without_answer_leak(
    quiz_client, monkeypatch
):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)
    failed = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 0, "1": 1, "2": 3}},
    )
    assert failed.status_code == 201
    assert failed.json()["performance"]["is_weak"] is True

    from app.routes import note_learning
    from app.schemas.note_learning import (
        NoteRemedialContent,
        NoteRemedialReview,
        NoteRemedialSection,
    )
    from app.schemas.quiz import AnswerCheckItem, AnswerCheckOutput, Question, QuestionOption

    remedial_questions = [
        Question(
            stem=f"Check question {index}",
            options=[
                QuestionOption(text=f"Remedial choice {option}", misunderstanding=None if option == 2 else "A wrong idea")
                for option in range(4)
            ],
            correct_index=2,
            explanation="Choice 2 follows the corrected concept.",
            difficulty="easy",
        )
        for index in range(2)
    ]
    generated = NoteRemedialContent(
        title="Fractions: review the key idea",
        sections=[
            NoteRemedialSection(
                purpose="misconception",
                heading="The mistaken idea",
                body="This explanation carefully identifies why the selected answer is incorrect.",
                example="For example, compare one half with one third.",
            ),
            NoteRemedialSection(
                purpose="counter_example",
                heading="Try a counter-example",
                body="A concrete counter-example helps show why the mistaken rule does not work.",
                example="One half is larger than one third.",
            ),
            NoteRemedialSection(
                purpose="correct_idea",
                heading="Remember the correct idea",
                body="Use the denominator and numerator carefully when comparing these values.",
                example="Draw equal-sized shapes before comparing the fractions.",
            ),
        ],
        check_questions=remedial_questions,
    )
    calls = []

    async def fake_call(role, system, message, schema, **_kwargs):
        calls.append((role, schema, message))
        if schema is NoteRemedialContent:
            return generated
        if schema is AnswerCheckOutput:
            return AnswerCheckOutput(answers=[
                AnswerCheckItem(index=0, chosen_index=2),
                AnswerCheckItem(index=1, chosen_index=2),
            ])
        if schema is NoteRemedialReview:
            return NoteRemedialReview(ok=True, issues=[])
        raise AssertionError(f"Unexpected schema: {schema}")

    monkeypatch.setattr(note_learning, "call_structured", fake_call)
    response = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/generate?content_version=1",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_content_version"] == 1
    assert body["remedial_version"] == 1
    assert len(body["sections"]) == 3
    assert len(body["check_questions"]) == 2
    assert all("correct_index" not in question and "explanation" not in question for question in body["check_questions"])
    from app.db import SessionLocal
    from app.note_models import NoteTopicQuizAnswerKey
    with SessionLocal() as db:
        remedial_key = db.query(NoteTopicQuizAnswerKey).filter_by(
            note_id=note_id,
            topic_id=topic_id,
            source_content_version=1,
            quiz_type="remedial",
            remedial_version=1,
        ).one()
        assert remedial_key.answer_key["questions"][0]["correct_index"] == 2
    assert "Question 2" in calls[0][2]
    assert "Misconception 3" in calls[0][2]

    fetched = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial?content_version=1"
    )
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]

    submitted = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={
            "answers": {"0": 2, "1": 0},
            "idempotency_key": "90a2d4c1-1f23-4b6a-8c90-123456789abc",
        },
    )
    assert submitted.status_code == 201, submitted.text
    graded = submitted.json()
    assert graded["score"] == 1
    assert graded["total_questions"] == 2
    assert graded["results"][0]["correct_option_index"] == 2
    assert graded["results"][0]["explanation"] == "Choice 2 follows the corrected concept."
    assert graded["results"][0]["is_correct"] is True

    repeated = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={
            "answers": {"0": 2, "1": 0},
            "idempotency_key": "90a2d4c1-1f23-4b6a-8c90-123456789abc",
        },
    )
    assert repeated.status_code == 201
    assert repeated.json()["id"] == graded["id"]

    fetched_attempt = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts/{graded['id']}"
    )
    assert fetched_attempt.status_code == 200
    assert fetched_attempt.json()["results"] == graded["results"]

    attempt_history = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts"
    )
    assert attempt_history.status_code == 200
    assert [row["id"] for row in attempt_history.json()] == [graded["id"]]

    invalid = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={"answers": {"2": 1}},
    )
    assert invalid.status_code == 400

    conflicting_key = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={
            "answers": {"0": 1, "1": 0},
            "idempotency_key": "90a2d4c1-1f23-4b6a-8c90-123456789abc",
        },
    )
    assert conflicting_key.status_code == 409

    boolean_option = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={"answers": {"0": True}},
    )
    assert boolean_option.status_code == 400

    # A new source content revision can also have remedial_version=1.
    # Reusing the old idempotency key must not return the old revision's attempt.
    version_two_questions = [
        {
            "stem": f"Revised question {index}",
            "options": [
                {
                    "text": f"Revised choice {option}",
                    "misunderstanding": None if option == 2 else f"Revised misconception {option}",
                }
                for option in range(4)
            ],
            "correct_index": 2,
            "explanation": "Choice 2 is correct for this revised question.",
            "difficulty": "easy",
        }
        for index in range(3)
    ]
    updated = quiz_client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 1,
            "content": {
                "notes": {"title": "Fractions revised", "sections": [], "key_points": []},
                "questions": {"questions": version_two_questions},
            },
        },
    )
    assert updated.status_code == 200, updated.text
    weak_v2 = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts",
        json={"answers": {"0": 0, "1": 1, "2": 3}},
    )
    assert weak_v2.status_code == 201, weak_v2.text
    assert weak_v2.json()["content_version"] == 2
    remedial_v2 = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/generate?content_version=2",
    )
    assert remedial_v2.status_code == 201, remedial_v2.text
    assert remedial_v2.json()["source_content_version"] == 2
    assert remedial_v2.json()["remedial_version"] == 1
    old_attempt_under_new_revision = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts/{graded['id']}"
    )
    assert old_attempt_under_new_revision.status_code == 404
    old_revision_attempt = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts/{graded['id']}?content_version=1"
    )
    assert old_revision_attempt.status_code == 200
    old_revision_history = quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts?content_version=1"
    )
    assert [row["id"] for row in old_revision_history.json()] == [graded["id"]]
    reused_across_revisions = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={
            "answers": {"0": 2, "1": 0},
            "idempotency_key": "90a2d4c1-1f23-4b6a-8c90-123456789abc",
        },
    )
    assert reused_across_revisions.status_code == 409

    authenticate(USER_B)
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial?content_version=1"
    ).status_code == 404
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts/{graded['id']}"
    ).status_code == 404
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/attempts"
    ).status_code == 404
    assert quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/1/submit",
        json={"answers": {"0": 2}},
    ).status_code == 404


def test_topic_content_and_version_apis_never_expose_answer_keys(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = _create_quiz_topic(quiz_client, monkeypatch)

    for path in (
        f"/api/notes/{note_id}/topics/{topic_id}",
        f"/api/notes/{note_id}/topics/{topic_id}/versions",
    ):
        response = quiz_client.get(path)
        assert response.status_code == 200, response.text
        assert "correct_index" not in response.text
        assert "explanation" not in response.text
        assert "misunderstanding" not in response.text

    from app.db import SessionLocal
    from app.note_models import NoteTopicContentVersion, NoteTopicQuizAnswerKey

    with SessionLocal() as db:
        public_revision = db.query(NoteTopicContentVersion).filter_by(
            note_id=note_id, topic_id=topic_id, version=1
        ).one()
        private_key = db.query(NoteTopicQuizAnswerKey).filter_by(
            note_id=note_id,
            topic_id=topic_id,
            source_content_version=1,
            quiz_type="topic",
        ).one()
        assert "correct_index" not in str(public_revision.content)
        assert "explanation" not in str(public_revision.content)
        assert private_key.answer_key["questions"][0]["correct_index"] == 2
        assert private_key.answer_key["questions"][0]["explanation"] == "Explanation 0"
