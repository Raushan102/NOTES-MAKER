"""Security and confirmation tests for DOST's MCP edit workflow."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app

USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def mcp_client():
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id, "email": f"{user_id}@example.com", "role": "authenticated"
    }


def make_topic(client: TestClient, monkeypatch) -> tuple[int, int]:
    from app.routes import note_hierarchy
    from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan

    async def plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Fractions")])
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", plan)
    note = client.post("/api/notes", json={"title": "Mathematics", "subject": "Mathematics"})
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    syllabus = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Unit 1: Fractions"})
    assert syllabus.status_code == 201, syllabus.text
    topic_id = syllabus.json()["units"][0]["topics"][0]["topic_id"]
    initial = {
        "notes": {
            "title": "Fractions",
            "sections": [{"heading": "Parts", "body": "A fraction represents equal parts of a whole."}],
            "key_points": ["The denominator cannot be zero."],
        },
        "questions": {"questions": []},
    }
    saved = client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={"expected_version": 0, "content": initial},
    )
    assert saved.status_code == 200, saved.text
    return note_id, topic_id


def revised_content(text: str) -> dict:
    return {
        "notes": {
            "title": "Fractions",
            "sections": [{"heading": "Parts", "body": text}],
            "key_points": ["The denominator cannot be zero."],
        },
        "questions": {"questions": []},
    }


def test_dost_proposal_requires_user_action_and_saves_one_audited_revision(mcp_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = make_topic(mcp_client, monkeypatch)
    from app.mcp_server import propose_edit_for_owner, read_topic_for_owner

    proposal = propose_edit_for_owner(
        USER_A, note_id, topic_id, 1, revised_content("A fraction is part of a whole."),
        "Clarified the definition using simpler wording.",
    )
    assert proposal["status"] == "pending_confirmation"
    assert "confirmation_code" not in proposal
    assert read_topic_for_owner(USER_A, note_id, topic_id)["content_version"] == 1

    authenticate(USER_B)
    denied = mcp_client.post(
        f"/api/notes/{note_id}/edit-proposals/{proposal['proposal_id']}/confirm",
        json={"confirm": True},
    )
    assert denied.status_code == 404

    authenticate(USER_A)
    saved_response = mcp_client.post(
        f"/api/notes/{note_id}/edit-proposals/{proposal['proposal_id']}/confirm",
        json={"confirm": True},
    )
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    assert saved["status"] == "confirmed"
    assert saved["content_version"] == 2
    assert read_topic_for_owner(USER_A, note_id, topic_id)["content_version"] == 2

    replay = mcp_client.post(
        f"/api/notes/{note_id}/edit-proposals/{proposal['proposal_id']}/confirm",
        json={"confirm": True},
    )
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True

    from app.db import SessionLocal
    from app.note_models import NoteTopicContentVersion

    with SessionLocal() as db:
        revision = db.query(NoteTopicContentVersion).filter_by(
            note_id=note_id, topic_id=topic_id, version=2
        ).one()
        assert revision.change_source == "dost"
        assert revision.change_summary == "Clarified the definition using simpler wording."
        assert revision.changed_by == USER_A


def test_dost_proposal_becomes_stale_if_topic_changes_before_confirmation(mcp_client, monkeypatch):
    authenticate(USER_A)
    note_id, topic_id = make_topic(mcp_client, monkeypatch)
    from app.mcp_server import confirm_edit_for_owner, propose_edit_for_owner, read_topic_for_owner

    proposal = propose_edit_for_owner(
        USER_A, note_id, topic_id, 1, revised_content("Proposed wording."),
        "Improve the explanation.",
    )
    update = mcp_client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={"expected_version": 1, "content": revised_content("A newer user edit.")},
    )
    assert update.status_code == 200, update.text

    with pytest.raises(ValueError, match="changed after this preview"):
        confirm_edit_for_owner(USER_A, note_id, proposal["proposal_id"])
    assert read_topic_for_owner(USER_A, note_id, topic_id)["content"]["notes"]["sections"][0]["body"] == "A newer user edit."
