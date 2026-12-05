"""Tests for private multi-topic practice tests and grading."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan

USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id, "email": f"{user_id}@example.com", "role": "authenticated"
    }


def _create_two_topic_note(client: TestClient, monkeypatch) -> tuple[int, list[int]]:
    from app.routes import note_hierarchy

    async def plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(
                title="Unit 1",
                topics=[
                    NoteTopicPlan(title="Supply"),
                    NoteTopicPlan(title="Demand"),
                ],
            )
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", plan)
    note = client.post("/api/notes", json={
        "title": "Economics",
        "subject": "Economics",
        "language": "English",
    })
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    syllabus = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Unit 1: Supply and Demand"},
    )
    assert syllabus.status_code == 201, syllabus.text
    topic_ids = [topic["topic_id"] for topic in syllabus.json()["units"][0]["topics"]]

    for topic_id, correct in zip(topic_ids, (1, 2)):
        questions = [
            {
                "stem": f"Question {topic_id}-{index}",
                "options": [
                    {
                        "text": f"Option {option}",
                        "misunderstanding": None if option == correct else f"Misconception {option}",
                    }
                    for option in range(4)
                ],
                "correct_index": correct,
                "explanation": f"Explanation for topic {topic_id}, question {index}.",
                "difficulty": "easy",
            }
            for index in range(2)
        ]
        saved = client.put(
            f"/api/notes/{note_id}/topics/{topic_id}/content",
            json={
                "expected_version": 0,
                "content": {
                    "notes": {
                        "title": "Economics concept",
                        "sections": [],
                        "key_points": ["Supply and demand affect markets."],
                    },
                    "questions": {"questions": questions},
                },
            },
        )
        assert saved.status_code == 200, saved.text
        assert "correct_index" not in saved.text
    return note_id, topic_ids


def test_multi_topic_practice_test_hides_keys_then_grades_and_updates_topics(
    client, monkeypatch
):
    authenticate(USER_A)
    note_id, topic_ids = _create_two_topic_note(client, monkeypatch)
    created = client.post(
        f"/api/notes/{note_id}/practice-tests",
        json={
            "topic_ids": topic_ids,
            "idempotency_key": "e8c4b9c1-1a27-4d51-a0b0-8dd63cda0e7a",
        },
    )
    assert created.status_code == 201, created.text
    test = created.json()
    assert test["status"] == "open"
    assert test["total_questions"] == 4
    assert [question["topic_id"] for question in test["questions"]] == [
        topic_ids[0], topic_ids[0], topic_ids[1], topic_ids[1]
    ]
    assert "correct_index" not in created.text
    assert "explanation" not in created.text
    assert "misunderstanding" not in created.text

    repeated = client.post(
        f"/api/notes/{note_id}/practice-tests",
        json={
            "topic_ids": topic_ids,
            "idempotency_key": "e8c4b9c1-1a27-4d51-a0b0-8dd63cda0e7a",
        },
    )
    assert repeated.status_code == 201
    assert repeated.json()["id"] == test["id"]

    submitted = client.post(
        f"/api/notes/{note_id}/practice-tests/{test['id']}/submit",
        json={"answers": {"0": 1, "1": 0, "2": 2, "3": 1}},
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    assert result["status"] == "submitted"
    assert result["score"] == 2
    assert result["percentage"] == 50.0
    assert [row["correct_option_index"] for row in result["results"]] == [1, 1, 2, 2]
    assert result["results"][0]["explanation"].startswith("Explanation for topic")
    assert len(result["performance"]) == 2
    assert {row["topic_id"] for row in result["performance"]} == set(topic_ids)

    repeated_submit = client.post(
        f"/api/notes/{note_id}/practice-tests/{test['id']}/submit",
        json={"answers": {"0": 0}},
    )
    assert repeated_submit.status_code == 200
    assert repeated_submit.json()["results"] == result["results"]
    assert repeated_submit.json()["performance"] == result["performance"]

    boolean_answer = client.post(
        f"/api/notes/{note_id}/practice-tests/{test['id']}/submit",
        json={"answers": {"0": True}},
    )
    assert boolean_answer.status_code == 400

    history = client.get(f"/api/notes/{note_id}/practice-tests")
    assert history.status_code == 200
    assert [item["id"] for item in history.json()] == [test["id"]]

    authenticate(USER_B)
    assert client.get(
        f"/api/notes/{note_id}/practice-tests/{test['id']}"
    ).status_code == 404
    assert client.get(f"/api/notes/{note_id}/practice-tests").status_code == 404


def test_practice_test_rejects_topics_from_another_note(client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_ids = _create_two_topic_note(client, monkeypatch)
    other = client.post("/api/notes", json={"title": "English"})
    assert other.status_code == 201
    invalid_topic_id = client.post(
        f"/api/notes/{other.json()['id']}/practice-tests",
        json={"topic_ids": [True]},
    )
    assert invalid_topic_id.status_code == 400
    response = client.post(
        f"/api/notes/{other.json()['id']}/practice-tests",
        json={"topic_ids": [topic_ids[0]]},
    )
    assert response.status_code == 404
