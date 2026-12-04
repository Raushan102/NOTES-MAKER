"""GET /api/jobs/{id} and GET /api/jobs/{id}/events (server-sent events)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.schemas.topics import JobOut, JobResult
from app.services import jobs
from app.sse import SSE_HEADERS, sse

router = APIRouter()

POLL_SECONDS = 0.1
KEEPALIVE_SECONDS = 10.0


@router.get("/jobs/{job_id}", response_model=JobOut)
def job_status(job_id: int) -> JobOut:
    job = jobs.get_job(job_id)
    return JobOut(
        id=job.id,
        type=job.type,
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        result_ref=job.result_ref,
        error=job.error,
        result=JobResult(message=job.reason, detail=job.detail),
        created_at=job.created_at,
    )


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: int) -> StreamingResponse:
    """Follow a job: progress events with stage and percent, then done or failed.

    Events already produced are replayed first, so a client that connects late
    still sees the whole story.
    """
    job = jobs.get_job(job_id)

    async def stream() -> AsyncIterator[str]:
        if not jobs.manager.known(job_id):
            # The job was created by an earlier run of the server: its events are gone.
            status = job.status if job.status in ("done", "failed") else "failed"
            message = job.error or (
                "This job was interrupted when the server restarted."
                if status == "failed"
                else None
            )
            yield sse(
                status,
                {
                    "job_id": job_id,
                    "status": status,
                    "stage": job.stage,
                    "percent": job.progress,
                    "message": message,
                    "result": {"message": job.reason, "detail": job.detail or message},
                },
            )
            return
        index = 0
        idle = 0.0
        while True:
            events, closed = jobs.manager.snapshot(job_id)
            while index < len(events):
                event = events[index]
                index += 1
                final = event["status"] in ("done", "failed")
                yield sse(event["status"] if final else "progress", event)
                if final:
                    return
            if closed:
                return
            await asyncio.sleep(POLL_SECONDS)
            idle += POLL_SECONDS
            if idle >= KEEPALIVE_SECONDS:
                idle = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)
