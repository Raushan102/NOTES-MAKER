"""Tests for scheduling persisted note generation workers."""

from __future__ import annotations

import asyncio

from app.services import note_generation_jobs


OWNER = "77777777-7777-4777-8777-777777777777"


def test_scheduler_runs_worker_and_releases_task_reference(monkeypatch):
    started = []

    async def fake_worker(job_id: int, owner_id: str) -> None:
        started.append((job_id, owner_id))

    monkeypatch.setattr(note_generation_jobs, "run_note_generation_job", fake_worker)

    async def exercise():
        task = note_generation_jobs.schedule_note_generation_job(17, OWNER)
        await task
        await asyncio.sleep(0)
        assert task not in note_generation_jobs._GENERATION_TASKS

    asyncio.run(exercise())
    assert started == [(17, OWNER)]
