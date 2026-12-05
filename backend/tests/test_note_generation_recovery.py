"""Tests for restarting interrupted private note generation jobs."""

from __future__ import annotations

from datetime import timedelta

from app.db import SessionLocal
from app.models import UserNote, utcnow
from app.note_models import (
    NoteGenerationEvent,
    NoteGenerationJob,
    NoteSyllabusVersion,
    NoteTopic,
)
from app.services.note_generation_jobs import recover_interrupted_note_generation_jobs


OWNER = "55555555-5555-4555-8555-555555555555"


def test_startup_recovery_marks_interrupted_jobs_retryable():
    with SessionLocal() as db:
        note = UserNote(
            owner_id=OWNER,
            title="Accounting",
            note_data={"metadata": {"subject": "Accounting"}},
        )
        db.add(note)
        db.flush()
        syllabus = NoteSyllabusVersion(
            note_id=note.id,
            version=1,
            raw_text="Unit 1: Accounting basics",
            instructions_snapshot={},
            parse_status="completed",
        )
        topic = NoteTopic(
            note_id=note.id,
            stable_key="unit-1:basics",
            title="Accounting basics",
            generation_status="queued",
            content_version=0,
        )
        db.add_all([syllabus, topic])
        db.flush()
        job = NoteGenerationJob(
            owner_id=OWNER,
            note_id=note.id,
            topic_id=topic.id,
            syllabus_version_id=syllabus.id,
            expected_content_version=0,
            status="queued",
            stage="queued",
            progress=0,
            updated_at=utcnow() - timedelta(minutes=11),
        )
        db.add(job)
        db.flush()
        db.add(NoteGenerationEvent(
            job_id=job.id,
            owner_id=OWNER,
            note_id=note.id,
            topic_id=topic.id,
            event_type="queued",
            stage="queued",
            progress=0,
        ))
        job_id = job.id
        topic_id = topic.id
        db.commit()

    assert recover_interrupted_note_generation_jobs() == 1

    with SessionLocal() as db:
        job = db.get(NoteGenerationJob, job_id)
        topic = db.get(NoteTopic, topic_id)
        events = db.query(NoteGenerationEvent).filter_by(job_id=job_id).order_by(
            NoteGenerationEvent.id
        ).all()

    assert job.status == "failed"
    assert "server restarted" in job.error.lower()
    assert topic.generation_status == "pending"
    assert [event.event_type for event in events] == ["queued", "failed"]
