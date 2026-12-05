"""A failed forced generation must preserve the last good topic revision."""

from __future__ import annotations

import asyncio

import pytest

from app.auth import get_current_user
from app.main import app
from app.routes import note_generation
from app.services.note_generation_jobs import run_note_generation_job
from tests.test_note_generation_jobs import (
    USER_A,
    create_note_with_syllabus,
    install_generation_fake,
)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def test_failed_forced_generation_keeps_the_previous_revision(client, monkeypatch):
    fake = install_generation_fake(monkeypatch)

    def do_not_dispatch(*_args, **_kwargs):
        return None

    monkeypatch.setattr(note_generation, "schedule_note_generation_job", do_not_dispatch)
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)

    first = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert first.status_code == 202
    asyncio.run(run_note_generation_job(first.json()["id"], USER_A))

    # Force the next independent quiz check to fail before a new revision saves.
    fake.answer("AnswerCheckOutput", [0])
    second = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={"force": True},
    )
    assert second.status_code == 202
    asyncio.run(run_note_generation_job(second.json()["id"], USER_A))

    job = client.get(
        f"/api/notes/{note_id}/generation-jobs/{second.json()['id']}"
    ).json()
    assert job["status"] == "failed"

    structure = client.get(f"/api/notes/{note_id}/structure").json()
    topic = structure["units"][0]["topics"][0]
    assert topic["generation"]["status"] == "needs_update"
    assert topic["generation"]["content_version"] == 1
    assert topic["content"]["notes"]["title"] == "ERP Basics"

    from app.db import SessionLocal
    from app.note_models import NoteTopicContentVersion

    with SessionLocal() as db:
        revisions = db.query(NoteTopicContentVersion).filter_by(
            note_id=note_id, topic_id=topic_id
        ).all()
    assert len(revisions) == 1
