"""Tests for resuming persisted queued note generation jobs."""

from app.db import SessionLocal
from app.models import UserNote
from app.note_models import NoteGenerationJob, NoteSyllabusVersion, NoteTopic
from app.services import note_generation_jobs


OWNER = "66666666-6666-4666-8666-666666666666"


def test_startup_resumes_every_queued_job(monkeypatch):
    with SessionLocal() as db:
        note = UserNote(
            owner_id=OWNER,
            title="History",
            note_data={"metadata": {"subject": "History"}},
        )
        db.add(note)
        db.flush()
        syllabus = NoteSyllabusVersion(
            note_id=note.id,
            version=1,
            raw_text="Unit 1: Ancient history",
            instructions_snapshot={},
            parse_status="completed",
        )
        topic = NoteTopic(
            note_id=note.id,
            stable_key="ancient-history",
            title="Ancient history",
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
        )
        db.add(job)
        db.flush()
        job_id = job.id
        db.commit()

    scheduled = []
    monkeypatch.setattr(
        note_generation_jobs,
        "schedule_note_generation_job",
        lambda job_id, owner_id: scheduled.append((job_id, owner_id)),
    )

    assert note_generation_jobs.resume_queued_note_generation_jobs() == 1
    assert scheduled == [(job_id, OWNER)]
