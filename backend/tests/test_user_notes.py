"""Ownership tests for private JSON note storage."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate_as(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id,
        "email": f"{user_id}@example.com",
        "role": "authenticated",
    }


def test_private_notes_are_isolated_between_users(client):
    authenticate_as("11111111-1111-4111-8111-111111111111")
    created = client.post("/api/notes", json={
        "title": "My binary search notes",
        "note_data": {"sections": [{"heading": "Meaning", "body": "Search a sorted array."}]},
    })
    assert created.status_code == 201, created.text
    note_id = created.json()["id"]

    authenticate_as("22222222-2222-4222-8222-222222222222")
    assert client.get("/api/notes").json() == []
    assert client.get(f"/api/notes/{note_id}").status_code == 404
    second = client.post("/api/notes", json={
        "title": "My own notes",
        "note_data": {"sections": [{"heading": "Only mine", "body": "Private content."}]},
    })
    assert second.status_code == 201

    authenticate_as("11111111-1111-4111-8111-111111111111")
    own_notes = client.get("/api/notes").json()
    assert len(own_notes) == 1
    assert own_notes[0]["id"] == note_id
    assert own_notes[0]["note_data"]["sections"][0]["heading"] == "Meaning"


def test_private_notes_require_authentication(client):
    response = client.get("/api/notes")
    assert response.status_code == 401


def test_user_cannot_delete_another_users_note(client):
    authenticate_as("11111111-1111-4111-8111-111111111111")
    created = client.post("/api/notes", json={
        "title": "Owned note", "note_data": {"content": "secret"}
    })
    note_id = created.json()["id"]

    authenticate_as("22222222-2222-4222-8222-222222222222")
    assert client.delete(f"/api/notes/{note_id}").status_code == 404

    authenticate_as("11111111-1111-4111-8111-111111111111")
    assert client.delete(f"/api/notes/{note_id}").status_code == 204
    assert client.get(f"/api/notes/{note_id}").status_code == 404



def test_note_json_and_instruction_payloads_have_size_limits():
    from pydantic import ValidationError

    from app.schemas.user_notes import UserNoteCreate, UserNoteUpdate

    with pytest.raises(ValidationError):
        UserNoteCreate(title="Large instructions", instructions={"text": "x" * 10_000})
    with pytest.raises(ValidationError):
        UserNoteCreate(title="Large metadata", note_data={"payload": "x" * 20_000})
    with pytest.raises(ValidationError):
        UserNoteUpdate(instructions={"text": "x" * 10_000})


def test_note_metadata_patch_preserves_existing_instructions(client):
    authenticate_as("11111111-1111-4111-8111-111111111111")
    created = client.post("/api/notes", json={
        "title": "Economics",
        "subject": "Economics",
        "instructions": {"language": "English", "learner_level": "beginner"},
        "note_data": {"schema_version": 999},
    })
    assert created.status_code == 201, created.text
    note_id = created.json()["id"]
    assert created.json()["note_data"]["schema_version"] == 1

    updated = client.patch(
        f"/api/notes/{note_id}",
        json={"description": "Semester notes"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["note_data"]["metadata"]["description"] == "Semester notes"
    assert updated.json()["note_data"]["instructions"] == {
        "language": "English",
        "learner_level": "beginner",
    }
