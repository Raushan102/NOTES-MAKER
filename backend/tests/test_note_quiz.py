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
    return note_id, topic_id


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

    authenticate(USER_B)
    assert quiz_client.get(
        f"/api/notes/{note_id}/topics/{topic_id}/quiz/attempts/{result['id']}"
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
