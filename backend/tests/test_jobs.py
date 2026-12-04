"""Background jobs: progress events, failures, the per-topic lock."""

from __future__ import annotations

import time

from app.db import SessionLocal
from app.models import Job
from app.services import jobs
from tests.fakes import parse_sse
from tests.test_api import make_test, wait_until_done, wrong_answers


def test_events_stream_shows_progress_then_done(client, seeded, fake_llm) -> None:
    fake_llm.delay = 0.02
    fake_llm.use_good_data("linear-search")
    started = client.post("/api/topics/linear-search/generate", json={"force": True})
    assert started.status_code == 202
    job_id = started.json()["job_id"]

    response = client.get(f"/api/jobs/{job_id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert events[0]["event"] == "progress"
    assert events[0]["data"]["stage"] == "queued"
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["status"] == "done" and events[-1]["data"]["percent"] == 100
    stages = [event["data"]["stage"] for event in events]
    assert "Writing notes" in stages and "Checking the answers" in stages
    percents = [event["data"]["percent"] for event in events]
    assert percents == sorted(percents)

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["type"] == "content" and job["result_ref"] == "topic:linear-search"
    assert job["result"]["message"] is None  # no reason: the AI wrote the content
    assert client.get("/api/topics/linear-search/lesson").json()["status"]["lesson"] == "approved"


def test_events_are_replayed_to_a_late_client(client, seeded, fake_llm) -> None:
    fake_llm.use_good_data("binary-search")
    job_id = client.post("/api/topics/binary-search/generate", json={"force": True}).json()["job_id"]
    assert wait_until_done(client, job_id)["status"] == "done"
    events = parse_sse(client.get(f"/api/jobs/{job_id}/events").text)
    assert events[-1]["event"] == "done"
    assert len(events) >= 5  # every stage that already happened is still shown


def test_failed_remedial_job_has_a_clear_message(client, seeded, no_ai) -> None:
    test = make_test(client, ["binary-search"])
    result = client.post(
        f"/api/tests/{test['id']}/answers", json={"answers": wrong_answers(test)}
    ).json()
    job_id = result["remedial_job_ids"]["binary-search"]
    job = wait_until_done(client, job_id)
    assert job["status"] == "failed"
    assert job["error"] == "The AI could not write the remedial notes."
    assert job["result"] == {"message": "not_configured", "detail": job["error"]}
    assert "Traceback" not in job["error"] and "test-key" not in job["error"]
    events = parse_sse(client.get(f"/api/jobs/{job_id}/events").text)
    assert events[-1]["event"] == "failed"
    assert events[-1]["data"]["message"] == job["error"]
    assert events[-1]["data"]["result"] == job["result"]
    assert client.get("/api/topics/binary-search/remedial").status_code == 404
    # The topic is still weak even though the remedial notes could not be written.
    assert client.get("/api/performance").json()["weak_topics"] == ["binary-search"]


def test_job_result_carries_the_reason_code(client, seeded, no_ai) -> None:
    job_id = client.post("/api/topics/linear-search/generate", json={"force": True}).json()["job_id"]
    job = wait_until_done(client, job_id)
    assert job["status"] == "done"
    assert job["result"] == {
        "message": "not_configured",
        "detail": "Some checks failed, so the seed fallback was saved.",
    }
    events = parse_sse(client.get(f"/api/jobs/{job_id}/events").text)
    assert events[-1]["data"]["result"] == job["result"]


def test_lock_is_released_after_a_failed_job(client, seeded, no_ai) -> None:
    first = client.post("/api/topics/bubble-sort/generate")
    assert first.status_code == 202
    assert wait_until_done(client, first.json()["job_id"])["status"] == "done"  # seed fallback
    assert not jobs.manager.is_running("content:bubble-sort")
    second = client.post("/api/topics/bubble-sort/generate", json={"force": True})
    assert second.status_code == 202  # not 409


def test_events_for_a_job_from_before_a_restart(client, seeded, db) -> None:
    running = Job(type="content", status="running", stage="Writing notes", progress=45, result_ref="topic:bubble-sort")
    finished = Job(type="content", status="done", stage="done", progress=100, result_ref="topic:bubble-sort")
    db.add_all([running, finished])
    db.commit()

    events = parse_sse(client.get(f"/api/jobs/{running.id}/events").text)
    assert [event["event"] for event in events] == ["failed"]
    assert "server restarted" in events[0]["data"]["message"]

    events = parse_sse(client.get(f"/api/jobs/{finished.id}/events").text)
    assert [event["event"] for event in events] == ["done"]


def test_unknown_job_is_404(client) -> None:
    assert client.get("/api/jobs/4242").status_code == 404
    assert client.get("/api/jobs/4242/events").status_code == 404


def test_two_topics_can_generate_at_the_same_time(client, seeded, fake_llm) -> None:
    fake_llm.delay = 0.05
    fake_llm.use_good_data("linear-search")
    fake_llm.use_good_data("bubble-sort")
    first = client.post("/api/topics/linear-search/generate", json={"force": True})
    second = client.post("/api/topics/bubble-sort/generate", json={"force": True})
    assert first.status_code == 202 and second.status_code == 202
    assert first.json()["job_id"] != second.json()["job_id"]
    assert wait_until_done(client, first.json()["job_id"])["status"] == "done"
    assert wait_until_done(client, second.json()["job_id"])["status"] == "done"


def test_job_row_is_mirrored_while_running(client, seeded, fake_llm, db) -> None:
    fake_llm.delay = 0.05
    fake_llm.use_good_data("linear-search")
    job_id = client.post("/api/topics/linear-search/generate", json={"force": True}).json()["job_id"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with SessionLocal() as session:
            row = session.get(Job, job_id)
            if row.status == "running":
                break
        time.sleep(0.02)
    assert row.status in ("running", "done") and row.stage
