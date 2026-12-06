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


def test_remedial_generation_uses_agent_ecosystem_and_backend_keeps_versioned_save(
    quiz_client, monkeypatch, settings_override
):
    from pydantic import SecretStr
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.note_models import (
        NoteQuizAttempt,
        NoteSyllabusVersion,
        NoteTopic,
        NoteTopicContentVersion,
        NoteTopicPerformance,
    )
    from app.routes import note_learning

    authenticate(USER_A)
    note_id, topic_id = _make_note_topic(quiz_client, monkeypatch)
    with SessionLocal() as db:
        topic = db.scalar(select(NoteTopic).where(
            NoteTopic.id == topic_id, NoteTopic.note_id == note_id
        ))
        syllabus = db.scalar(select(NoteSyllabusVersion).where(
            NoteSyllabusVersion.note_id == note_id,
            NoteSyllabusVersion.parse_status == "completed",
        ).order_by(NoteSyllabusVersion.version.desc()))
        assert topic is not None and syllabus is not None
        topic.content_version = 2
        topic.generation_status = "completed"
        db.add(NoteTopicContentVersion(
            note_id=note_id,
            topic_id=topic_id,
            syllabus_version_id=syllabus.id,
            version=2,
            content={
                "notes": {"title": "Fractions", "sections": [], "key_points": []},
                "questions": {"questions": [{
                    "stem": "Which value is one half?",
                    "options": [
                        {"text": "1/2"}, {"text": "1/3"},
                        {"text": "1/4"}, {"text": "2/3"},
                    ],
                    "correct_index": 0,
                    "explanation": "One half is one of two equal parts.",
                    "difficulty": "easy",
                }]},
            },
            change_source="user",
            change_summary="Test revision",
            instructions_snapshot={"language": "English"},
            changed_by=USER_A,
        ))
        db.add(NoteTopicPerformance(
            owner_id=USER_A, note_id=note_id, topic_id=topic_id,
            content_version=2, answers=3, score=0.0, is_weak=True, is_mastered=False,
        ))
        db.add(NoteQuizAttempt(
            owner_id=USER_A, note_id=note_id, topic_id=topic_id,
            content_version=2, answers={"0": 1}, score=0, total_questions=1,
            results=[{
                "index": 0,
                "selected_option_index": 1,
                "is_correct": False,
                "misunderstanding": "Confuses the denominator with the selected part.",
            }],
        ))
        db.commit()

    settings_override(
        agent_ecosystem_enabled=True,
        agent_ecosystem_url="https://agents.example.test",
        agent_ecosystem_service_token=SecretStr("s" * 40),
    )
    seen = {}

    class FakeAgentClient:
        def __init__(self, **kwargs):
            seen["client_config"] = kwargs
            seen["calls"] = []

        async def run_task(self, *, goal, input, access_token):
            seen["calls"].append({
                "goal": goal,
                "input": input,
                "access_token": access_token,
            })
            call_index = len(seen["calls"])
            if call_index == 1:
                return {"content": {
                    "title": "Understand the denominator",
                    "sections": [
                        {
                            "purpose": "misconception",
                            "heading": "What went wrong",
                            "body": "The denominator does not tell how many parts were selected.",
                            "example": "In 1/2, the 2 describes the equal parts in the whole.",
                        },
                        {
                            "purpose": "counter_example",
                            "heading": "Compare two fractions",
                            "body": "A third and a half divide the same whole into different numbers of equal parts.",
                            "example": "One of two equal parts is larger than one of four equal parts.",
                        },
                        {
                            "purpose": "correct_idea",
                            "heading": "Read the fraction",
                            "body": "The numerator counts selected parts, while the denominator counts all equal parts.",
                            "example": "Three of five equal parts is written as 3/5.",
                        },
                    ],
                    "check_questions": [
                        {
                            "stem": "What does the denominator describe?",
                            "options": [
                                {"text": "Total equal parts", "misunderstanding": None},
                                {"text": "Selected parts", "misunderstanding": "Confuses numerator and denominator."},
                                {"text": "The whole number only", "misunderstanding": "Ignores equal partitions."},
                                {"text": "The number of questions", "misunderstanding": "Confuses unrelated counts."},
                            ],
                            "correct_index": 0,
                            "explanation": "The denominator counts all equal parts.",
                            "difficulty": "easy",
                        },
                        {
                            "stem": "In 3/5, what does 3 count?",
                            "options": [
                                {"text": "All five parts", "misunderstanding": "Confuses numerator and denominator."},
                                {"text": "Selected parts", "misunderstanding": None},
                                {"text": "The number five", "misunderstanding": "Reads the denominator as numerator."},
                                {"text": "The whole object count", "misunderstanding": "Confuses parts with objects."},
                            ],
                            "correct_index": 1,
                            "explanation": "The numerator counts the selected equal parts.",
                            "difficulty": "easy",
                        },
                    ],
                }}
            if call_index == 2:
                # This blind checker receives only stems/options, never the answer key.
                return {"content": {"answers": [
                    {"index": 0, "chosen_index": 0},
                    {"index": 1, "chosen_index": 1},
                ]}}
            return {"content": {"ok": True, "issues": []}}

    async def unexpected_direct_llm(*_args, **_kwargs):
        raise AssertionError("Direct backend LLM must not run when Agent Ecosystem is enabled")

    monkeypatch.setattr(note_learning, "AgentEcosystemClient", FakeAgentClient)
    monkeypatch.setattr(note_learning, "call_structured", unexpected_direct_llm)
    response = quiz_client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/remedial/generate?content_version=2",
        headers={"Authorization": "Bearer validated-user-session"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["remedial_version"] == 1
    assert len(response.json()["check_questions"]) == 2
    assert len(seen["calls"]) == 3
    assert all(call["access_token"] == "validated-user-session" for call in seen["calls"])
    assert "Confuses the denominator" in repr(seen["calls"][0]["input"])
    blind_input = seen["calls"][1]["input"]
    assert "correct_index" not in repr(blind_input)
    assert "explanation" not in repr(blind_input)
    assert all("validated-user-session" not in repr(call["input"]) for call in seen["calls"])
