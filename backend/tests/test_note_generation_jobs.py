"""Integration tests for authenticated private note-topic generation jobs."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.auth import get_current_user
from app.main import app
from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan
from tests.fakes import FakeLLM, make_question


USER_A = "33333333-3333-4333-8333-333333333333"
USER_B = "44444444-4444-4444-8444-444444444444"


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id,
        "email": f"{user_id}@example.com",
        "role": "authenticated",
    }


def install_generation_fake(monkeypatch):
    from app.llm import factory

    fake = FakeLLM()
    fake.answer("NoteGenerationNotes", {
        "title": "ERP Basics",
        "sections": [
            {
                "heading": f"Section {index}",
                "body": "Enterprise resource planning connects business activities through shared information.",
                "example": "A sales order updates inventory and finance records.",
            }
            for index in range(1, 4)
        ],
        "key_points": [
            "ERP integrates business processes.",
            "Departments work with shared data.",
            "Modules support different business functions.",
        ],
    })
    fake.answer("QuestionSet", {
        "questions": [
            make_question(f"ERP concept question number {index}?", index % 4)
            for index in range(5)
        ]
    })
    fake.answer("NoteGenerationReview", {
        "notes_ok": True,
        "questions_ok": True,
        "issues": [],
    })
    monkeypatch.setattr(factory, "get_llm", lambda role, model=None: fake)
    return fake


def create_note_with_syllabus(client, monkeypatch, owner_id=USER_A):
    from app.routes import note_hierarchy

    async def fake_syllabus(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Enterprise Systems", topics=[
                NoteTopicPlan(title="ERP Basics"),
            ]),
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", fake_syllabus)
    authenticate(owner_id)
    created = client.post("/api/notes", json={
        "title": "Management Information Systems",
        "note_data": {"metadata": {"subject": "ERP", "language": "English"}},
    })
    assert created.status_code == 201, created.text
    note_id = created.json()["id"]
    syllabus = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={
            "text": "Unit 1: Enterprise Systems\n- ERP Basics",
            "instructions": {"style": "simple", "learner_level": "beginner"},
        },
    )
    assert syllabus.status_code == 201, syllabus.text
    topic_id = syllabus.json()["units"][0]["topics"][0]["topic_id"]
    return note_id, topic_id


def test_private_note_topic_generation_saves_one_version_and_events(client, monkeypatch):
    fake = install_generation_fake(monkeypatch)
    from app.routes import note_generation
    from app.services.note_generation_jobs import run_note_generation_job as run_worker

    def do_not_dispatch(*_args, **_kwargs):
        return None

    monkeypatch.setattr(note_generation, "schedule_note_generation_job", do_not_dispatch)
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)

    queued = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]
    asyncio.run(run_worker(job_id, USER_A))

    job = client.get(f"/api/notes/{note_id}/generation-jobs/{job_id}").json()
    assert job["status"] == "completed"
    assert job["progress"] == 100

    structure = client.get(f"/api/notes/{note_id}/structure")
    topic = structure.json()["units"][0]["topics"][0]
    assert topic["generation"]["status"] == "completed"
    assert topic["generation"]["content_version"] == 1
    assert topic["content"]["notes"]["title"] == "ERP Basics"
    assert len(topic["content"]["questions"]["questions"]) == 5

    from app.db import SessionLocal
    from app.note_models import (
        NoteGenerationEvent, NoteGenerationJob, NoteTopicContentVersion,
        NoteTopicQuizAnswerKey,
    )

    with SessionLocal() as db:
        assert db.query(NoteGenerationJob).filter_by(id=job_id).count() == 1
        events = db.query(NoteGenerationEvent).filter_by(job_id=job_id).order_by(
            NoteGenerationEvent.id
        ).all()
        revisions = db.query(NoteTopicContentVersion).filter_by(topic_id=topic_id).all()
        answer_key = db.query(NoteTopicQuizAnswerKey).filter_by(
            note_id=note_id, topic_id=topic_id, source_content_version=1, quiz_type="topic"
        ).one()
    assert "correct_index" not in str(revisions[0].content)
    assert "explanation" not in str(revisions[0].content)
    assert answer_key.answer_key["questions"][0]["correct_index"] == 0
    assert [event.event_type for event in events][0] == "queued"
    assert events[-1].event_type == "completed"
    assert len(revisions) == 1
    assert fake.calls_for("AnswerCheckOutput") == 1


def test_note_generation_jobs_are_private_to_the_note_owner(client, monkeypatch):
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)
    authenticate(USER_B)

    response = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert response.status_code == 404
    assert client.get(f"/api/notes/{note_id}/generation-jobs/1").status_code == 404


def test_generation_does_not_replace_existing_content_without_force(client, monkeypatch):
    install_generation_fake(monkeypatch)
    from app.routes import note_generation
    from app.services.note_generation_jobs import run_note_generation_job as run_worker

    def do_not_dispatch(*_args, **_kwargs):
        return None

    monkeypatch.setattr(note_generation, "schedule_note_generation_job", do_not_dispatch)
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)

    first = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert first.status_code == 202
    asyncio.run(run_worker(first.json()["id"], USER_A))
    second = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert second.status_code == 200
    assert second.json()["id"] == 0
    assert second.json()["content"]["notes"]["title"] == "ERP Basics"



def test_force_generation_creates_a_new_revision_without_erasing_old_ones(client, monkeypatch):
    install_generation_fake(monkeypatch)
    from app.routes import note_generation
    from app.services.note_generation_jobs import run_note_generation_job as run_worker

    def do_not_dispatch(*_args, **_kwargs):
        return None

    monkeypatch.setattr(note_generation, "schedule_note_generation_job", do_not_dispatch)
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)

    first = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert first.status_code == 202
    asyncio.run(run_worker(first.json()["id"], USER_A))

    second = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={"force": True},
    )
    assert second.status_code == 202
    asyncio.run(run_worker(second.json()["id"], USER_A))

    from app.db import SessionLocal
    from app.note_models import NoteTopicContentVersion

    with SessionLocal() as db:
        revisions = db.query(NoteTopicContentVersion).filter_by(
            note_id=note_id, topic_id=topic_id
        ).order_by(NoteTopicContentVersion.version).all()

    assert [revision.version for revision in revisions] == [1, 2]
    assert revisions[0].content["notes"]["title"] == "ERP Basics"
    assert revisions[1].content["notes"]["title"] == "ERP Basics"



def test_generation_endpoint_schedules_the_persisted_job(client, monkeypatch):
    from app.routes import note_generation

    scheduled = []
    monkeypatch.setattr(
        note_generation,
        "schedule_note_generation_job",
        lambda job_id, owner_id: scheduled.append((job_id, owner_id)),
    )
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)

    response = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert response.status_code == 202
    assert scheduled == [(response.json()["id"], USER_A)]

    job = client.get(
        f"/api/notes/{note_id}/generation-jobs/{response.json()['id']}"
    )
    assert job.status_code == 200
    assert job.json()["status"] == "queued"

    repeated = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert repeated.status_code == 202
    assert repeated.json()["id"] == response.json()["id"]
    assert scheduled == [(response.json()["id"], USER_A)]



def test_private_agent_progress_callback_requires_service_secret_and_is_monotonic(client, monkeypatch):
    from types import SimpleNamespace
    from pydantic import SecretStr
    from app.db import SessionLocal
    from app.note_models import NoteGenerationJob, NoteTopic
    from app.routes import note_generation

    monkeypatch.setattr(
        note_generation,
        "schedule_note_generation_job",
        lambda *_args, **_kwargs: None,
    )
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)
    queued = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    assert queued.status_code == 202
    job_id = queued.json()["id"]

    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        topic = db.query(NoteTopic).filter_by(id=topic_id).one()
        job.status = "generating"
        job.stage = "Generating with the agent ecosystem"
        job.progress = 15
        topic.generation_status = "generating"
        db.commit()

    monkeypatch.setattr(
        note_generation,
        "get_settings",
        lambda: SimpleNamespace(
            agent_ecosystem_enabled=True,
            agent_ecosystem_service_token=SecretStr("s" * 40),
        ),
    )
    endpoint = f"/api/notes/{note_id}/generation-jobs/{job_id}/agent-progress"
    denied = client.post(
        endpoint,
        headers={"X-Agent-Service-Token": "wrong"},
        json={"stage": "Planning the task", "progress": 20},
    )
    assert denied.status_code == 401

    updated = client.post(
        endpoint,
        headers={"X-Agent-Service-Token": "s" * 40},
        json={"stage": "Executing planned work packages", "progress": 35},
    )
    assert updated.status_code == 204

    # A delayed callback must never move progress backwards.
    delayed = client.post(
        endpoint,
        headers={"X-Agent-Service-Token": "s" * 40},
        json={"stage": "Planning the task", "progress": 20},
    )
    assert delayed.status_code == 204

    authenticate(USER_A)
    status_response = client.get(
        f"/api/notes/{note_id}/generation-jobs/{job_id}"
    )
    assert status_response.status_code == 200
    assert status_response.json()["progress"] == 35
    assert status_response.json()["stage"] == "Executing planned work packages"



def test_restart_recovery_reconciles_a_revision_saved_before_worker_crash(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import utcnow
    from app.note_models import NoteGenerationJob, NoteTopic, NoteTopicContentVersion
    from app.services.note_generation_jobs import recover_interrupted_note_generation_jobs

    monkeypatch.setattr(
        __import__("app.routes.note_generation", fromlist=["schedule_note_generation_job"]),
        "schedule_note_generation_job",
        lambda *_args, **_kwargs: None,
    )
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)
    queued = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    job_id = queued.json()["id"]

    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        topic = db.query(NoteTopic).filter_by(id=topic_id).one()
        job.status = "generating"
        job.updated_at = utcnow() - timedelta(minutes=20)
        topic.content_version = 1
        topic.generation_status = "completed"
        db.add(NoteTopicContentVersion(
            note_id=note_id,
            topic_id=topic_id,
            syllabus_version_id=job.syllabus_version_id,
            version=1,
            content={"notes": {"title": "Already saved"}},
            change_source="assistant",
            change_summary="Generated by the agent ecosystem",
            instructions_snapshot={},
            changed_by=USER_A,
        ))
        db.commit()

    assert recover_interrupted_note_generation_jobs() == 1
    with SessionLocal() as db:
        recovered = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        assert recovered.status == "completed"
        assert recovered.progress == 100
        assert recovered.error is None


def test_restart_does_not_resume_queued_ecosystem_job_without_fresh_user_token(client, monkeypatch):
    from types import SimpleNamespace
    from app.db import SessionLocal
    from app.note_models import NoteGenerationJob, NoteTopic
    from app.routes import note_generation
    from app.services import note_generation_jobs

    monkeypatch.setattr(
        note_generation,
        "schedule_note_generation_job",
        lambda *_args, **_kwargs: None,
    )
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)
    queued = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate",
        json={},
    )
    job_id = queued.json()["id"]
    monkeypatch.setattr(
        note_generation_jobs,
        "get_settings",
        lambda: SimpleNamespace(agent_ecosystem_enabled=True),
    )

    assert note_generation_jobs.resume_queued_note_generation_jobs() == 0
    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        topic = db.query(NoteTopic).filter_by(id=topic_id).one()
        assert job.status == "failed"
        assert "Sign in again" in job.error
        assert topic.generation_status == "pending"


def test_active_generation_heartbeat_refreshes_stale_timestamp_without_changing_progress(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import utcnow
    from app.note_models import NoteGenerationJob
    from app.services.note_generation_jobs import _heartbeat_generation_job

    monkeypatch.setattr(
        __import__("app.routes.note_generation", fromlist=["schedule_note_generation_job"]),
        "schedule_note_generation_job",
        lambda *_args, **_kwargs: None,
    )
    note_id, topic_id = create_note_with_syllabus(client, monkeypatch)
    queued = client.post(
        f"/api/notes/{note_id}/topics/{topic_id}/generate", json={}
    )
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]
    stale_time = utcnow() - timedelta(minutes=20)
    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        job.status = "generating"
        job.progress = 37
        job.stage = "Researching sources"
        job.updated_at = stale_time
        db.commit()

    assert _heartbeat_generation_job(job_id, USER_A) is True
    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        assert job.updated_at > stale_time
        assert job.progress == 37
        assert job.stage == "Researching sources"
        job.status = "completed"
        db.commit()

    with SessionLocal() as db:
        completed_time = db.query(NoteGenerationJob).filter_by(id=job_id).one().updated_at

    assert _heartbeat_generation_job(job_id, USER_A) is False
    with SessionLocal() as db:
        job = db.query(NoteGenerationJob).filter_by(id=job_id).one()
        assert job.updated_at == completed_time
