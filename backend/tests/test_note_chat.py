"""Tests for private, subject-aware Dost conversations."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan
from tests.fakes import parse_sse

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


def _make_note_topic(client: TestClient, monkeypatch) -> tuple[int, int]:
    from app.routes import note_hierarchy

    async def plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Fractions")])
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", plan)
    note = client.post("/api/notes", json={
        "title": "Mathematics",
        "subject": "Mathematics",
        "language": "English",
        "instructions": {"language": "English", "learner_level": "beginner"},
    })
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    syllabus = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Unit 1: Fractions"},
    )
    assert syllabus.status_code == 201, syllabus.text
    topic_id = syllabus.json()["units"][0]["topics"][0]["topic_id"]
    saved = client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 0,
            "content": {
                "notes": {
                    "title": "Understanding fractions",
                    "sections": [{
                        "heading": "Numerator and denominator",
                        "body": "The numerator counts selected equal parts. The denominator tells how many equal parts make the whole.",
                        "example": "Three of four equal parts is three quarters.",
                    }],
                    "key_points": ["The denominator must be non-zero."],
                },
                "questions": {"questions": []},
            },
        },
    )
    assert saved.status_code == 200, saved.text
    return note_id, topic_id


def test_private_note_chat_uses_only_selected_note_and_saves_history(
    quiz_client: TestClient, monkeypatch
):
    authenticate(USER_A)
    note_id, topic_id = _make_note_topic(quiz_client, monkeypatch)
    from app.routes import note_chat

    captured: dict[str, str] = {}

    async def fake_stream(role, system_prompt, user_prompt):
        captured["role"] = role
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        yield "The numerator tells us how many equal parts are selected."
        yield " The denominator tells how many equal parts form the whole."

    monkeypatch.setattr(note_chat.retry, "stream_chat", fake_stream)
    response = quiz_client.post(
        f"/api/notes/{note_id}/chat",
        json={"topic_id": topic_id, "message": "What is a numerator?"},
    )
    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events[-1]["event"] == "chat.done"
    assert events[-1]["data"]["reply"].startswith("The numerator")
    assert captured["role"] == "chat"
    assert "Mathematics" in captured["system"]
    assert "Fractions" in captured["system"]
    assert "Numerator and denominator" in captured["system"]
    assert "What is a numerator?" in captured["user"]

    history = quiz_client.get(
        f"/api/notes/{note_id}/chat/history?topic_id={topic_id}"
    )
    assert history.status_code == 200
    messages = history.json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["text"] == "What is a numerator?"
    assert messages[1]["text"] == events[-1]["data"]["reply"]
    assert messages[0]["note_id"] == note_id
    assert messages[0]["topic_id"] == topic_id

    authenticate(USER_B)
    assert quiz_client.get(
        f"/api/notes/{note_id}/chat/history?topic_id={topic_id}"
    ).status_code == 404


def test_private_note_chat_rejects_topic_from_another_note(quiz_client, monkeypatch):
    authenticate(USER_A)
    note_id, _topic_id = _make_note_topic(quiz_client, monkeypatch)
    other = quiz_client.post("/api/notes", json={"title": "English"})
    assert other.status_code == 201
    other_note_id = other.json()["id"]
    from app.routes import note_chat

    async def fake_stream(*_args):
        yield "This should never run."

    monkeypatch.setattr(note_chat.retry, "stream_chat", fake_stream)
    response = quiz_client.post(
        f"/api/notes/{other_note_id}/chat",
        json={"topic_id": _topic_id, "message": "Explain this."},
    )
    assert response.status_code == 404


def test_private_note_chat_uses_agent_ecosystem_when_enabled(
    quiz_client, monkeypatch, settings_override
):
    from pydantic import SecretStr
    from app.routes import note_chat

    authenticate(USER_A)
    note_id, topic_id = _make_note_topic(quiz_client, monkeypatch)
    settings_override(
        agent_ecosystem_enabled=True,
        agent_ecosystem_url="https://agents.example.test",
        agent_ecosystem_service_token=SecretStr("s" * 40),
    )
    seen = {}

    class FakeAgentClient:
        def __init__(self, **kwargs):
            seen["client_config"] = kwargs

        async def run_task(self, *, goal, input, access_token):
            seen["goal"] = goal
            seen["input"] = input
            seen["access_token"] = access_token
            return {
                "content": {"reply": "The numerator shows how many equal parts are selected."},
                "synthesis_metadata": {"verified": True},
            }

    async def unexpected_direct_chat(*_args, **_kwargs):
        raise AssertionError("Direct backend chat must not run when Agent Ecosystem is enabled")

    monkeypatch.setattr(note_chat, "AgentEcosystemClient", FakeAgentClient)
    monkeypatch.setattr(note_chat.retry, "stream_chat", unexpected_direct_chat)

    response = quiz_client.post(
        f"/api/notes/{note_id}/chat",
        headers={"Authorization": "Bearer validated-user-session"},
        json={"topic_id": topic_id, "message": "What is a numerator?"},
    )
    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events[-1]["event"] == "chat.done"
    assert events[-1]["data"]["reply"].startswith("The numerator")
    assert seen["access_token"] == "validated-user-session"
    assert "validated-user-session" not in repr(seen["input"])
    assert "What is a numerator?" in repr(seen["input"])
