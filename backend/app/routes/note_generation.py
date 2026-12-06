"""Authenticated endpoints for private note-topic generation jobs."""

from __future__ import annotations

import asyncio
import hmac
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.config import get_settings
from app.db import SessionLocal
from app.db import get_user_db
from app.models import UserNote
from app.note_models import (
    NoteGenerationEvent,
    NoteGenerationJob,
    NoteSyllabusVersion,
    NoteTopic,
    NoteTopicContentVersion,
    NoteTopicPlacement,
)
from app.services.note_quiz_keys import split_quiz_content
from app.schemas.note_generation import NoteGenerationJobOut, NoteGenerationRequest
from app.services.note_generation_jobs import _event, owner_session, schedule_note_generation_job
from app.sse import SSE_HEADERS, sse

router = APIRouter(prefix="/notes", tags=["private note generation"])


def _owned_note(db: Session, note_id: int, owner_id: str) -> UserNote:
    note = db.scalar(
        select(UserNote).where(
            UserNote.id == note_id,
            UserNote.owner_id == owner_id,
        )
    )
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    return note


@router.post(
    "/{note_id}/topics/{topic_id}/generate",
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_note_topic(
    note_id: int,
    topic_id: int,
    request: Request,
    response: Response,
    payload: NoteGenerationRequest | None = None,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> dict:
    """Queue one topic's notes and quiz without touching any other subject."""
    _owned_note(db, note_id, user["id"])
    topic = db.scalar(
        select(NoteTopic).where(
            NoteTopic.id == topic_id,
            NoteTopic.note_id == note_id,
        ).with_for_update()
    )
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found.")

    syllabus = db.scalar(
        select(NoteSyllabusVersion)
        .where(
            NoteSyllabusVersion.note_id == note_id,
            NoteSyllabusVersion.parse_status == "completed",
        )
        .order_by(NoteSyllabusVersion.version.desc())
        .limit(1)
    )
    if syllabus is None:
        raise HTTPException(status_code=409, detail="Parse a syllabus before generating topic content.")

    placed = db.scalar(
        select(NoteTopicPlacement.id).where(
            NoteTopicPlacement.note_id == note_id,
            NoteTopicPlacement.syllabus_version_id == syllabus.id,
            NoteTopicPlacement.topic_id == topic_id,
        ).limit(1)
    )
    if placed is None or topic.generation_status == "archived":
        raise HTTPException(status_code=409, detail="This topic is not part of the current syllabus.")

    force = bool(payload and payload.force)
    if topic.generation_status in ("queued", "generating"):
        active_job = db.scalar(
            select(NoteGenerationJob)
            .where(
                NoteGenerationJob.owner_id == user["id"],
                NoteGenerationJob.note_id == note_id,
                NoteGenerationJob.topic_id == topic_id,
                NoteGenerationJob.status.in_(("queued", "generating")),
            )
            .order_by(NoteGenerationJob.created_at.desc())
            .limit(1)
        )
        if active_job is not None:
            response.status_code = status.HTTP_202_ACCEPTED
            return {
                "id": active_job.id,
                "note_id": note_id,
                "topic_id": topic_id,
                "status": active_job.status,
                "stage": active_job.stage,
                "progress": active_job.progress,
                "error": active_job.error,
            }
        raise HTTPException(status_code=409, detail="The topic is marked as generating but has no active job.")

    if topic.content_version > 0 and topic.generation_status == "completed" and not force:
        response.status_code = status.HTTP_200_OK
        latest = db.scalar(
            select(NoteTopicContentVersion)
            .where(NoteTopicContentVersion.note_id == note_id,
                   NoteTopicContentVersion.topic_id == topic_id)
            .order_by(NoteTopicContentVersion.version.desc())
            .limit(1)
        )
        return {
            "id": 0,
            "note_id": note_id,
            "topic_id": topic_id,
            "status": "completed",
            "stage": "completed",
            "progress": 100,
            "error": None,
            "message": "Topic content already exists. Send force=true to regenerate it.",
            "content": split_quiz_content(latest.content)[0] if latest is not None else None,
        }

    job = NoteGenerationJob(
        owner_id=user["id"],
        note_id=note_id,
        topic_id=topic_id,
        syllabus_version_id=syllabus.id,
        expected_content_version=topic.content_version,
        status="queued",
        stage="queued",
        progress=0,
    )
    db.add(job)
    try:
        db.flush()
        db.add(NoteGenerationEvent(
            job_id=job.id,
            owner_id=user["id"],
            note_id=note_id,
            topic_id=topic_id,
            event_type="queued",
            stage="queued",
            progress=0,
            message="Generation queued.",
        ))
        topic.generation_status = "queued"
        topic.generation_error = None
        db.commit()
        db.refresh(job)
    except IntegrityError as exc:
        db.rollback()
        with owner_session(user["id"]) as session:
            active_job = session.scalar(
                select(NoteGenerationJob)
                .where(
                    NoteGenerationJob.owner_id == user["id"],
                    NoteGenerationJob.note_id == note_id,
                    NoteGenerationJob.topic_id == topic_id,
                    NoteGenerationJob.status.in_(("queued", "generating")),
                )
                .order_by(NoteGenerationJob.created_at.desc())
                .limit(1)
            )
        if active_job is not None:
            response.status_code = status.HTTP_202_ACCEPTED
            return {
                "id": active_job.id,
                "note_id": note_id,
                "topic_id": topic_id,
                "status": active_job.status,
                "stage": active_job.stage,
                "progress": active_job.progress,
                "error": active_job.error,
            }
        raise HTTPException(
            status_code=409,
            detail="A generation job conflicts with the current topic state. Refresh and retry.",
        ) from exc

    if get_settings().agent_ecosystem_enabled:
        authorization = request.headers.get("authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not token.strip():
            raise HTTPException(status_code=401, detail="A valid Bearer access token is required.")
        # The token is captured only by this in-memory task. It is never written
        # to the job row, database events, checkpoints, or logs.
        schedule_note_generation_job(job.id, user["id"], access_token=token.strip())
    else:
        schedule_note_generation_job(job.id, user["id"])
    # Yield once so the durable worker can claim the queued row before the
    # request returns; the remaining work continues in the server event loop.
    await asyncio.sleep(0)
    response.status_code = status.HTTP_202_ACCEPTED
    return {
        "id": job.id,
        "note_id": note_id,
        "topic_id": topic_id,
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "error": job.error,
    }


class AgentGenerationProgressIn(BaseModel):
    stage: str = Field(min_length=1, max_length=160)
    progress: int = Field(ge=0, le=98)


@router.post("/{note_id}/generation-jobs/{job_id}/agent-progress", status_code=204)
def update_agent_generation_progress(
    note_id: int,
    job_id: int,
    payload: AgentGenerationProgressIn,
    x_agent_service_token: str | None = Header(default=None),
) -> Response:
    """Private service-to-service progress callback; never accepts a user token."""
    expected = get_settings().agent_ecosystem_service_token.get_secret_value()
    if (
        not get_settings().agent_ecosystem_enabled
        or len(expected) < 32
        or not x_agent_service_token
        or not hmac.compare_digest(x_agent_service_token, expected)
    ):
        raise HTTPException(status_code=401, detail="Unauthorized")

    # Resolve the owner using the backend's private service DB connection, then
    # perform the mutation again under that owner's normal RLS context.
    with SessionLocal() as lookup:
        identity = lookup.execute(
            select(NoteGenerationJob.owner_id).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.note_id == note_id,
            )
        ).scalar_one_or_none()
    if identity is None:
        raise HTTPException(status_code=404, detail="Generation job not found.")

    with owner_session(identity) as db:
        job = db.scalar(
            select(NoteGenerationJob).where(
                NoteGenerationJob.id == job_id,
                NoteGenerationJob.note_id == note_id,
                NoteGenerationJob.owner_id == identity,
            ).with_for_update()
        )
        if job is None:
            raise HTTPException(status_code=404, detail="Generation job not found.")
        if job.status != "generating":
            return Response(status_code=204)
        stage = payload.stage.strip()
        if not stage:
            raise HTTPException(status_code=422, detail="Progress stage cannot be empty.")
        previous_progress = job.progress
        next_progress = max(previous_progress, payload.progress)
        if payload.progress >= previous_progress and (
            next_progress > previous_progress or stage != job.stage
        ):
            from app.models import utcnow
            job.progress = next_progress
            job.stage = stage
            job.updated_at = utcnow()
            _event(db, job, "progress", stage, next_progress)
            db.commit()
    return Response(status_code=204)


@router.get("/{note_id}/generation-jobs/{job_id}", response_model=NoteGenerationJobOut)
def get_note_generation_job(
    note_id: int,
    job_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> NoteGenerationJobOut:
    _owned_note(db, note_id, user["id"])
    job = db.scalar(
        select(NoteGenerationJob).where(
            NoteGenerationJob.id == job_id,
            NoteGenerationJob.note_id == note_id,
            NoteGenerationJob.owner_id == user["id"],
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Generation job not found.")
    return NoteGenerationJobOut(
        id=job.id,
        note_id=job.note_id,
        topic_id=job.topic_id,
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        error=job.error,
    )


@router.get("/{note_id}/generation-jobs/{job_id}/events")
async def note_generation_events(
    note_id: int,
    job_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> StreamingResponse:
    _owned_note(db, note_id, user["id"])
    job = db.scalar(
        select(NoteGenerationJob).where(
            NoteGenerationJob.id == job_id,
            NoteGenerationJob.note_id == note_id,
            NoteGenerationJob.owner_id == user["id"],
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Generation job not found.")

    async def stream() -> AsyncIterator[str]:
        last_id = 0
        idle = 0.0
        while True:
            with owner_session(user["id"]) as session:
                events = session.scalars(
                    select(NoteGenerationEvent)
                    .where(
                        NoteGenerationEvent.job_id == job_id,
                        NoteGenerationEvent.note_id == note_id,
                        NoteGenerationEvent.owner_id == user["id"],
                        NoteGenerationEvent.id > last_id,
                    )
                    .order_by(NoteGenerationEvent.id)
                    .limit(100)
                ).all()
                current = session.scalar(
                    select(NoteGenerationJob.status).where(
                        NoteGenerationJob.id == job_id,
                        NoteGenerationJob.note_id == note_id,
                        NoteGenerationJob.owner_id == user["id"],
                    )
                )
                payloads = [
                    {
                        "id": event.id,
                        "job_id": event.job_id,
                        "status": event.event_type,
                        "stage": event.stage,
                        "percent": event.progress,
                        "message": event.message,
                    }
                    for event in events
                ]
            for event in payloads:
                last_id = event["id"]
                yield sse(event["status"], event)
            if current is None:
                return
            if current in ("completed", "failed") and not payloads:
                return
            if current in ("completed", "failed") and payloads:
                # The final event has already been delivered.
                if payloads[-1]["status"] in ("completed", "failed"):
                    return
            await asyncio.sleep(0.5)
            idle += 0.5
            if idle >= 10:
                idle = 0
                yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)
