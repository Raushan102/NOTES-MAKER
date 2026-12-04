"""Background generation jobs.

One job at a time per topic (a lock in JobManager). Progress is kept in
memory as a list of events so the SSE endpoint can replay and follow it, and
mirrored into the jobs table so GET /jobs/{id} works at any time.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from app.db import SessionLocal
from app.errors import AppError, ConflictError, NotFoundError
from app.llm.reasons import reason_code
from app.models import Job
from app.services import content as content_service
from app.services.limits import limiter

logger = logging.getLogger("app.jobs")

Runner = Callable[[content_service.Progress], Awaitable[dict[str, Any]]]


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[str, int] = {}  # lock key -> job id
        self._events: dict[int, list[dict[str, Any]]] = {}
        self._closed: set[int] = set()
        self._tasks: set[asyncio.Task[Any]] = set()

    def reserve(self, key: str) -> None:
        """Take the lock for a topic. Raises ConflictError when it is taken."""
        with self._lock:
            if key in self._running:
                raise ConflictError("Generation is already running for this topic.")
            self._running[key] = -1

    def attach(self, key: str, job_id: int) -> None:
        with self._lock:
            self._running[key] = job_id

    def release(self, key: str) -> None:
        with self._lock:
            self._running.pop(key, None)

    def is_running(self, key: str) -> bool:
        with self._lock:
            return key in self._running

    def publish(
        self,
        job_id: int,
        stage: str,
        percent: int,
        *,
        status: str = "running",
        message: str | None = None,
        reason: str | None = None,
    ) -> None:
        with self._lock:
            events = self._events.setdefault(job_id, [])
            event: dict[str, Any] = {
                "job_id": job_id,
                "status": status,
                "stage": stage,
                "percent": percent,
                "message": message,
            }
            if status in ("done", "failed"):
                # The result: a short reason code and the plain sentence.
                event["result"] = {"message": reason, "detail": message}
            events.append(event)
            if len(events) > 200:
                del events[:-200]

    def close(self, job_id: int) -> None:
        with self._lock:
            self._closed.add(job_id)

    def snapshot(self, job_id: int) -> tuple[list[dict[str, Any]], bool]:
        with self._lock:
            return list(self._events.get(job_id, [])), job_id in self._closed

    def known(self, job_id: int) -> bool:
        with self._lock:
            return job_id in self._events

    def track(self, task: asyncio.Task[Any]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def reset(self) -> None:
        """Forget everything. Used by tests."""
        with self._lock:
            self._running.clear()
            self._events.clear()
            self._closed.clear()


manager = JobManager()


def get_job(job_id: int) -> Job:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            raise NotFoundError(f"No job with id {job_id}.")
        return job


def _create_job(job_type: str, result_ref: str) -> int:
    with SessionLocal() as db:
        job = Job(type=job_type, status="queued", stage="queued", progress=0, result_ref=result_ref)
        db.add(job)
        db.commit()
        return job.id


def _set_job(job_id: int, **fields: Any) -> None:
    try:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is None:
                return
            for name, value in fields.items():
                setattr(job, name, value)
            db.commit()
    except Exception:
        logger.warning("could not update job %s", job_id)


async def _run(job_id: int, key: str, runner: Runner) -> None:
    last_percent = 0

    def report(stage: str, percent: int) -> None:
        nonlocal last_percent
        last_percent = max(last_percent, min(percent, 99))
        manager.publish(job_id, stage, last_percent)
        _set_job(job_id, status="running", stage=stage, progress=last_percent)

    try:
        outcome = await runner(report)
        message = outcome.get("message") if isinstance(outcome, dict) else None
        reason = (outcome.get("reason") or None) if isinstance(outcome, dict) else None
        manager.publish(job_id, "done", 100, status="done", message=message, reason=reason)
        _set_job(job_id, status="done", stage="done", progress=100, error=None, reason=reason, detail=message)
    except Exception as exc:
        if isinstance(exc, AppError):
            message = exc.message
            logger.warning("job %s failed: %s", job_id, message)
        else:
            message = "The generation job failed because of an unexpected server error."
            logger.exception("job %s failed", job_id)
        code = reason_code(exc)
        manager.publish(job_id, "failed", last_percent, status="failed", message=message, reason=code)
        _set_job(job_id, status="failed", stage="failed", error=message, reason=code, detail=message)
    finally:
        manager.close(job_id)
        manager.release(key)


def _start(key: str, job_type: str, result_ref: str, runner: Runner) -> Job:
    manager.reserve(key)
    try:
        job_id = _create_job(job_type, result_ref)
    except Exception:
        manager.release(key)
        raise
    manager.attach(key, job_id)
    manager.publish(job_id, "queued", 0, status="queued")
    manager.track(asyncio.create_task(_run(job_id, key, runner)))
    return get_job(job_id)


def start_content_job(slug: str) -> Job:
    """Start the content graph for a topic. Raises 404, 409 or 429."""
    with SessionLocal() as db:
        content_service.topic_by_slug(db, slug)
    limiter.check_generation()
    return _start(
        f"content:{slug}",
        "content",
        f"topic:{slug}",
        lambda report: content_service.generate_for_topic(slug, report=report),
    )


def start_remedial_job(slug: str, wrong_answers: list[dict[str, Any]]) -> Job:
    """Start the remedial graph for a topic. Raises 409 or 429."""
    limiter.check_generation()
    return _start(
        f"remedial:{slug}",
        "remedial",
        f"topic:{slug}",
        lambda report: content_service.generate_remedial(slug, wrong_answers, report=report),
    )
