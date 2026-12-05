"""Durable, owner-scoped generation jobs for private note topics."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.config import get_settings
from app.errors import ConflictError, NotFoundError
from app.models import UserNote, utcnow
from app.note_models import (
    NoteGenerationEvent,
    NoteGenerationJob,
    NoteSyllabusVersion,
    NoteTopic,
    NoteTopicContentVersion,
    NoteTopicQuizAnswerKey,
    NoteTopicPlacement,
    NoteUnit,
)
from app.services.note_generation import generate_topic_content
from app.services.agent_ecosystem_client import AgentEcosystemClient
from app.services.note_quiz_keys import split_quiz_content

logger = logging.getLogger("app.note_generation_jobs")


@contextmanager
def owner_session(owner_id: str) -> Iterator[Session]:
    """Open a worker session whose every transaction uses the owner's RLS identity."""
    db = SessionLocal()
    db.info["auth_user_id"] = owner_id
    try:
        yield db
    finally:
        db.close()


def _event(
    db: Session,
    job: NoteGenerationJob,
    event_type: str,
    stage: str,
    progress: int,
    message: str | None = None,
) -> None:
    db.add(NoteGenerationEvent(
        job_id=job.id,
        owner_id=job.owner_id,
        note_id=job.note_id,
        topic_id=job.topic_id,
        event_type=event_type,
        stage=stage,
        progress=progress,
        message=message,
    ))


def _set_progress(
    job_id: int,
    owner_id: str,
    stage: str,
    progress: int,
) -> None:
    with owner_session(owner_id) as db:
        job = db.scalar(
            select(NoteGenerationJob).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.owner_id == owner_id,
            )
        )
        if job is None or job.status != "generating":
            return
        job.stage = stage
        job.progress = max(job.progress, min(progress, 98))
        job.updated_at = utcnow()
        _event(db, job, "progress", stage, job.progress)
        db.commit()


def _heartbeat_generation_job(job_id: int, owner_id: str) -> bool:
    """Refresh a live worker lease without changing user-visible progress."""
    with owner_session(owner_id) as db:
        job = db.scalar(
            select(NoteGenerationJob).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.owner_id == owner_id,
            ).with_for_update()
        )
        if job is None or job.status != "generating":
            return False
        job.updated_at = utcnow()
        db.commit()
        return True


async def _heartbeat_generation_job_loop(job_id: int, owner_id: str) -> None:
    """Keep long-running provider calls from being mistaken for crashed jobs."""
    while True:
        await asyncio.sleep(30)
        active = await asyncio.to_thread(_heartbeat_generation_job, job_id, owner_id)
        if not active:
            return


def _language_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "English"
    normalized = value.strip().replace("_", "-").casefold()
    known = {
        "en": "English",
        "en-in": "English",
        "hi": "Hindi",
        "hi-in": "Hindi",
        "bn": "Bengali",
        "ta": "Tamil",
        "te": "Telugu",
        "mr": "Marathi",
        "gu": "Gujarati",
        "ur": "Urdu",
    }
    return known.get(normalized, value.strip())


def _load_context(job_id: int, owner_id: str) -> dict[str, Any]:
    with owner_session(owner_id) as db:
        job = db.scalar(
            select(NoteGenerationJob).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.owner_id == owner_id,
            )
        )
        if job is None:
            raise NotFoundError("Generation job not found.")
        note = db.scalar(
            select(UserNote).where(
                UserNote.id == job.note_id,
                UserNote.owner_id == owner_id,
            )
        )
        topic = db.scalar(
            select(NoteTopic).where(
                NoteTopic.id == job.topic_id,
                NoteTopic.note_id == job.note_id,
            )
        )
        syllabus = db.scalar(
            select(NoteSyllabusVersion).where(
                NoteSyllabusVersion.id == job.syllabus_version_id,
                NoteSyllabusVersion.note_id == job.note_id,
                NoteSyllabusVersion.parse_status == "completed",
            )
        )
        placement = db.scalar(
            select(NoteTopicPlacement).where(
                NoteTopicPlacement.note_id == job.note_id,
                NoteTopicPlacement.syllabus_version_id == job.syllabus_version_id,
                NoteTopicPlacement.topic_id == job.topic_id,
            ).limit(1)
        )
        if note is None or topic is None or syllabus is None or placement is None:
            raise ConflictError("The note syllabus changed before generation could start.")

        unit = db.scalar(
            select(NoteUnit).where(
                NoteUnit.id == placement.unit_id,
                NoteUnit.note_id == job.note_id,
                NoteUnit.syllabus_version_id == syllabus.id,
            )
        )
        path: list[str] = [placement.title]
        parent_id = placement.parent_placement_id
        while parent_id is not None:
            parent = db.scalar(
                select(NoteTopicPlacement).where(
                    NoteTopicPlacement.id == parent_id,
                    NoteTopicPlacement.note_id == job.note_id,
                    NoteTopicPlacement.syllabus_version_id == syllabus.id,
                )
            )
            if parent is None:
                raise ConflictError("The topic hierarchy is incomplete.")
            path.append(parent.title)
            parent_id = parent.parent_placement_id
        path.reverse()

        note_data = note.note_data if isinstance(note.note_data, dict) else {}
        metadata = note_data.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        instructions = syllabus.instructions_snapshot or {}
        instructions = instructions if isinstance(instructions, dict) else {}
        sibling_titles = db.scalars(
            select(NoteTopicPlacement.title)
            .where(
                NoteTopicPlacement.note_id == job.note_id,
                NoteTopicPlacement.syllabus_version_id == syllabus.id,
                NoteTopicPlacement.unit_id == placement.unit_id,
                NoteTopicPlacement.parent_placement_id == placement.parent_placement_id,
            )
            .order_by(NoteTopicPlacement.position)
        ).all()
        requested_language = instructions.get("language") or metadata.get("language") or "English"
        return {
            "note_id": note.id,
            "note_title": note.title,
            "subject": metadata.get("subject") or note.title,
            "description": metadata.get("description") or "",
            "language": _language_name(requested_language),
            "learner_level": instructions.get(
                "learner_level", instructions.get("explanation_level", "beginner")
            ),
            "unit_title": unit.title if unit is not None else "",
            "topic_title": topic.title,
            "topic_path": path,
            "sibling_topics": sibling_titles,
            "syllabus_version": syllabus.version,
            "instructions": instructions,
        }


def _mark_failed(job_id: int, owner_id: str, exc: Exception) -> None:
    message = getattr(exc, "message", None)
    if not isinstance(message, str) or not message:
        message = "Content generation failed because of an unexpected server error."
    message = message[:1000]
    with owner_session(owner_id) as db:
        job = db.scalar(
            select(NoteGenerationJob).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.owner_id == owner_id,
            ).with_for_update()
        )
        if job is None or job.status in ("completed", "failed"):
            return
        topic = db.scalar(
            select(NoteTopic).where(
                NoteTopic.id == job.topic_id,
                NoteTopic.note_id == job.note_id,
            ).with_for_update()
        )
        revision = db.scalar(
            select(NoteTopicContentVersion).where(
                NoteTopicContentVersion.note_id == job.note_id,
                NoteTopicContentVersion.topic_id == job.topic_id,
                NoteTopicContentVersion.version == job.expected_content_version + 1,
                NoteTopicContentVersion.syllabus_version_id == job.syllabus_version_id,
            )
        )
        # The ecosystem saves content through a separate authenticated API call.
        # A timeout can happen after that transaction commits but before this
        # worker receives the save receipt. Reconcile that exact audited revision
        # before marking the job failed; never infer success from a version bump alone.
        committed_generation = (
            topic is not None
            and topic.content_version == job.expected_content_version + 1
            and topic.generation_status == "completed"
            and revision is not None
            and revision.change_summary in {
                "Generated by the agent ecosystem",
                "Generated and reviewed topic notes and quiz",
            }
        )
        if committed_generation:
            job.status = "completed"
            job.stage = "completed"
            job.progress = 100
            job.error = None
            job.updated_at = utcnow()
            job.completed_at = utcnow()
            _event(
                db, job, "completed", "completed", 100,
                "Recovered the committed topic revision after a generation response failure.",
            )
            db.commit()
            return

        job.status = "failed"
        job.stage = "failed"
        job.error = message
        job.updated_at = utcnow()
        job.completed_at = utcnow()
        if (
            topic is not None
            and topic.content_version == job.expected_content_version
            and topic.generation_status in ("queued", "generating")
        ):
            topic.generation_status = "needs_update" if topic.content_version else "failed"
            topic.generation_error = message
            topic.updated_at = utcnow()
        _event(db, job, "failed", "failed", job.progress, message)
        db.commit()


async def run_note_generation_job(
    job_id: int, owner_id: str, access_token: str | None = None
) -> None:
    """Generate in the background and save only if the source version is still current."""
    expected_content_version: int | None = None
    note_id: int | None = None
    topic_id: int | None = None
    try:
        with owner_session(owner_id) as db:
            job = db.scalar(
                select(NoteGenerationJob).where(
                    NoteGenerationJob.id == job_id,
                    NoteGenerationJob.owner_id == owner_id,
                ).with_for_update()
            )
            if job is None or job.status != "queued":
                return
            expected_content_version = job.expected_content_version
            note_id = job.note_id
            topic_id = job.topic_id
            job.status = "generating"
            job.stage = "Preparing topic context"
            job.progress = 5
            job.updated_at = utcnow()
            topic = db.scalar(
                select(NoteTopic).where(
                    NoteTopic.id == job.topic_id,
                    NoteTopic.note_id == job.note_id,
                ).with_for_update()
            )
            if topic is None:
                raise NotFoundError("Topic not found.")
            topic.generation_status = "generating"
            topic.generation_error = None
            _event(db, job, "progress", job.stage, job.progress)
            db.commit()

        context = _load_context(job_id, owner_id)
        settings = get_settings()
        if settings.agent_ecosystem_enabled:
            if not access_token:
                raise ConflictError(
                    "Agent ecosystem generation needs a fresh sign-in. Retry this topic generation."
                )
            _set_progress(job_id, owner_id, "Generating with the agent ecosystem", 15)
            client = AgentEcosystemClient(
                base_url=settings.agent_ecosystem_url,
                service_token=settings.agent_ecosystem_service_token.get_secret_value(),
                timeout_seconds=settings.agent_ecosystem_timeout_seconds,
            )
            heartbeat = asyncio.create_task(
                _heartbeat_generation_job_loop(job_id, owner_id)
            )
            try:
                try:
                    receipt = await client.generate_topic(
                        job_id=job_id,
                        note_id=note_id,
                        topic_id=topic_id,
                        expected_content_version=expected_content_version,
                        access_token=access_token,
                    )
                except Exception as exc:
                    raise ConflictError(
                        "The agent ecosystem could not complete topic generation. You can retry this job."
                    ) from exc
            finally:
                heartbeat.cancel()
                try:
                    await heartbeat
                except asyncio.CancelledError:
                    pass
            expected_saved_version = (expected_content_version or 0) + 1
            if receipt["saved"]["version"] != expected_saved_version:
                raise ConflictError(
                    "The topic version changed during ecosystem generation. Refresh before retrying."
                )
            with owner_session(owner_id) as db:
                job = db.scalar(
                    select(NoteGenerationJob).where(
                        NoteGenerationJob.id == job_id,
                        NoteGenerationJob.owner_id == owner_id,
                    ).with_for_update()
                )
                topic = db.scalar(
                    select(NoteTopic).where(
                        NoteTopic.id == topic_id,
                        NoteTopic.note_id == note_id,
                    ).with_for_update()
                )
                if (
                    job is None
                    or topic is None
                    or job.status != "generating"
                    or topic.content_version != expected_saved_version
                ):
                    raise ConflictError(
                        "The topic changed before the ecosystem job could be finalized."
                    )
                job.status = "completed"
                job.stage = "completed"
                job.progress = 100
                job.error = None
                job.updated_at = utcnow()
                job.completed_at = utcnow()
                _event(db, job, "completed", "completed", 100, "Topic content is ready.")
                db.commit()
            return

        generated, models = await generate_topic_content(
            context,
            report=lambda stage, percent: _set_progress(
                job_id, owner_id, stage, percent
            ),
        )

        with owner_session(owner_id) as db:
            job = db.scalar(
                select(NoteGenerationJob).where(
                    NoteGenerationJob.id == job_id,
                    NoteGenerationJob.owner_id == owner_id,
                ).with_for_update()
            )
            if job is None or job.status != "generating":
                return
            topic = db.scalar(
                select(NoteTopic).where(
                    NoteTopic.id == job.topic_id,
                    NoteTopic.note_id == job.note_id,
                ).with_for_update()
            )
            latest_syllabus = db.scalar(
                select(NoteSyllabusVersion)
                .where(
                    NoteSyllabusVersion.note_id == job.note_id,
                    NoteSyllabusVersion.parse_status == "completed",
                )
                .order_by(NoteSyllabusVersion.version.desc())
                .limit(1)
            )
            still_placed = latest_syllabus is not None and db.scalar(
                select(NoteTopicPlacement.id).where(
                    NoteTopicPlacement.note_id == job.note_id,
                    NoteTopicPlacement.syllabus_version_id == latest_syllabus.id,
                    NoteTopicPlacement.topic_id == job.topic_id,
                ).limit(1)
            ) is not None
            if (
                topic is None
                or topic.content_version != job.expected_content_version
                or latest_syllabus is None
                or latest_syllabus.id != job.syllabus_version_id
                or not still_placed
            ):
                raise ConflictError(
                    "The note or topic changed during generation. The generated draft was not saved."
                )

            new_version = job.expected_content_version + 1
            generated_content, answer_key = split_quiz_content(
                generated.model_dump(mode="json")
            )
            revision = NoteTopicContentVersion(
                note_id=job.note_id,
                topic_id=job.topic_id,
                syllabus_version_id=job.syllabus_version_id,
                version=new_version,
                content={**generated_content, "models": models},
                change_source="regeneration",
                change_summary="Generated and reviewed topic notes and quiz",
                instructions_snapshot=context["instructions"],
                changed_by=owner_id,
            )
            db.add(revision)
            db.flush()
            if answer_key is not None:
                db.add(NoteTopicQuizAnswerKey(
                    owner_id=owner_id,
                    note_id=job.note_id,
                    topic_id=job.topic_id,
                    source_content_version=new_version,
                    quiz_type="topic",
                    answer_key=answer_key,
                ))
            topic.content_version = new_version
            topic.generation_status = "completed"
            topic.generation_error = None
            topic.updated_at = utcnow()
            job.status = "completed"
            job.stage = "completed"
            job.progress = 100
            job.error = None
            job.updated_at = utcnow()
            job.completed_at = utcnow()
            _event(db, job, "completed", "completed", 100, "Topic content is ready.")
            db.commit()
    except asyncio.CancelledError:
        logger.warning("private note generation job %s was cancelled", job_id)
        try:
            await asyncio.to_thread(
                _mark_failed,
                job_id,
                owner_id,
                ConflictError("Generation was cancelled before completion. Retry this topic."),
            )
        except Exception:
            logger.exception(
                "could not persist cancellation for private note generation job %s",
                job_id,
            )
        raise
    except Exception as exc:
        logger.exception("private note generation job %s failed", job_id)
        try:
            _mark_failed(job_id, owner_id, exc)
        except Exception:
            # The job row remains inspectable if a transient DB failure prevents
            # recording the terminal error. Never mask the original exception.
            logger.exception("could not persist failure for private note generation job %s", job_id)


def recover_interrupted_note_generation_jobs() -> int:
    """Mark in-flight jobs from a previous server process as failed and retryable."""
    recovered = 0
    with SessionLocal() as db:
        jobs = db.scalars(
            select(NoteGenerationJob).where(
                NoteGenerationJob.status.in_(("queued", "generating")),
                NoteGenerationJob.updated_at < utcnow() - timedelta(minutes=10),
            ).with_for_update(skip_locked=True)
        ).all()
        for job in jobs:
            topic = db.scalar(
                select(NoteTopic).where(
                    NoteTopic.id == job.topic_id,
                    NoteTopic.note_id == job.note_id,
                )
            )
            revision = db.scalar(
                select(NoteTopicContentVersion).where(
                    NoteTopicContentVersion.note_id == job.note_id,
                    NoteTopicContentVersion.topic_id == job.topic_id,
                    NoteTopicContentVersion.version == job.expected_content_version + 1,
                    NoteTopicContentVersion.syllabus_version_id == job.syllabus_version_id,
                )
            )
            # The save may have committed just before the process died. Reconcile
            # only an exact ecosystem/legacy generation revision; never infer
            # success from a version increment alone (a user may have edited it).
            committed_generation = (
                topic is not None
                and topic.content_version == job.expected_content_version + 1
                and topic.generation_status == "completed"
                and revision is not None
                and revision.change_summary in {
                    "Generated by the agent ecosystem",
                    "Generated and reviewed topic notes and quiz",
                }
            )
            if committed_generation:
                job.status = "completed"
                job.stage = "completed"
                job.progress = 100
                job.error = None
                job.updated_at = utcnow()
                job.completed_at = utcnow()
                _event(
                    db, job, "completed", "completed", 100,
                    "Recovered the committed topic revision after a restart.",
                )
                recovered += 1
                continue

            job.status = "failed"
            job.stage = "failed"
            job.error = (
                "Generation was interrupted when the server restarted. "
                "Sign in again and retry this topic."
            )
            job.updated_at = utcnow()
            job.completed_at = utcnow()
            if (
                topic is not None
                and topic.content_version == job.expected_content_version
                and topic.generation_status in ("queued", "generating")
            ):
                topic.generation_status = "needs_update" if topic.content_version else "pending"
                topic.generation_error = job.error
                topic.updated_at = utcnow()
            _event(db, job, "failed", "failed", job.progress, job.error)
            recovered += 1
        if recovered:
            db.commit()
    return recovered



_GENERATION_TASKS: set[asyncio.Task[None]] = set()


def schedule_note_generation_job(
    job_id: int, owner_id: str, access_token: str | None = None
) -> asyncio.Task[None]:
    """Schedule a persisted job; user tokens remain transient in process memory."""
    if access_token is None:
        task = asyncio.create_task(run_note_generation_job(job_id, owner_id))
    else:
        task = asyncio.create_task(
            run_note_generation_job(job_id, owner_id, access_token)
        )
    _GENERATION_TASKS.add(task)
    task.add_done_callback(_GENERATION_TASKS.discard)
    return task


def resume_queued_note_generation_jobs() -> int:
    """Resume safe queued jobs; never replay ecosystem work without a fresh JWT."""
    if get_settings().agent_ecosystem_enabled:
        interrupted = 0
        with SessionLocal() as db:
            queued = db.scalars(
                select(NoteGenerationJob).where(
                    NoteGenerationJob.status == "queued"
                ).with_for_update(skip_locked=True)
            ).all()
            for job in queued:
                job.status = "failed"
                job.stage = "failed"
                job.error = (
                    "The server restarted before generation began. "
                    "Sign in again and retry this topic."
                )
                job.updated_at = utcnow()
                job.completed_at = utcnow()
                topic = db.scalar(
                    select(NoteTopic).where(
                        NoteTopic.id == job.topic_id,
                        NoteTopic.note_id == job.note_id,
                    )
                )
                if (
                    topic is not None
                    and topic.content_version == job.expected_content_version
                    and topic.generation_status == "queued"
                ):
                    topic.generation_status = "needs_update" if topic.content_version else "pending"
                    topic.generation_error = job.error
                    topic.updated_at = utcnow()
                _event(db, job, "failed", "failed", job.progress, job.error)
                interrupted += 1
            if interrupted:
                db.commit()
        return 0

    with SessionLocal() as db:
        queued = db.execute(
            select(NoteGenerationJob.id, NoteGenerationJob.owner_id).where(
                NoteGenerationJob.status == "queued"
            )
        ).all()
    count = 0
    for job_id, owner_id in queued:
        schedule_note_generation_job(job_id, owner_id)
        count += 1
    return count
