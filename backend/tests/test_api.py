"""API: health, topics, lesson, tests, performance, reports, errors."""

from __future__ import annotations

import time

from app.db import SessionLocal
from app.models import (
    STUDENT_ID,
    Content,
    ContentVersion,
    MistakeReport,
    Question,
    TestAttempt,
    Topic,
)
from app.services import content as content_service
from app.services import jobs
from app.services.limits import limiter


def make_test(client, slugs: list[str]) -> dict:
    response = client.post("/api/tests", json={"topic_slugs": slugs})
    assert response.status_code == 201, response.text
    return response.json()


def answers_for(test: dict, correct: bool) -> list[dict]:
    """Answers for a test, all right or all wrong (the key comes from the database)."""
    with SessionLocal() as db:
        key = {
            question.id: question.correct_index
            for question in db.query(Question).filter(
                Question.id.in_([item["id"] for item in test["questions"]])
            )
        }
    return [
        {
            "question_id": question["id"],
            "chosen_index": (
                key[question["id"]] if correct else (key[question["id"]] + 1) % 4
            ),
        }
        for question in test["questions"]
    ]


def wrong_answers(test: dict) -> list[dict]:
    return answers_for(test, correct=False)


def right_answers(test: dict) -> list[dict]:
    return answers_for(test, correct=True)


def approve_seed_content(slug: str, *, title: str | None = None) -> None:
    """Save a topic's seed content as if the AI had written it and it was approved."""
    from app.seed.load_seed import load_seed_bundle

    entry = next(item for item in load_seed_bundle() if item.slug == slug)
    notes = {**entry.notes, "title": title or entry.notes["title"]}
    with SessionLocal() as db:
        topic = content_service.topic_by_slug(db, slug)
        for kind, data in (
            ("notes", notes),
            ("lesson", entry.lesson),
            ("questions", {"questions": entry.questions}),
        ):
            content_service.save_content(
                db, topic.id, kind, data, status="approved", model_used="test", changed_by="test"
            )
        db.commit()


def wait_until_done(client, job_id: int) -> dict:
    deadline = time.monotonic() + 20
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "failed") or time.monotonic() > deadline:
            return job
        time.sleep(0.05)


def test_startup_loads_the_seed_into_an_empty_database(clean_state, monkeypatch) -> None:
    """A fresh database is filled with the seed topics when the server starts."""
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import app

    monkeypatch.setattr(get_settings(), "auto_load_seed", True)
    with TestClient(app) as started:
        assert [topic["slug"] for topic in started.get("/api/topics").json()] == [
            "linear-search",
            "binary-search",
            "bubble-sort",
            "bst-insert-traversal",
        ]
    assert started.get("/api/topics/binary-search/lesson").status_code == 200


def test_health(client) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["provider"] == "gemini"
    assert body["api_key_configured"] is True  # the test key is set, never sent anywhere
    assert body["models"] == {role: "fake-model" for role in ("notes", "quiz", "review", "chat")}
    assert body["limits"]["daily_generate"] == 30
    assert body["limits"]["chat_hourly"] == 60
    assert "test-key" not in str(body)


def test_ai_check_calls_every_role_once(client, seeded, fake_llm) -> None:
    fake_llm.defaults["Ping"] = {"ok": True}
    fake_llm.chat_reply = "ok"
    body = client.post("/api/health/ai-check").json()
    assert [item["role"] for item in body["results"]] == ["notes", "quiz", "review", "chat"]
    assert all(item["ok"] and item["reason"] is None for item in body["results"])
    assert all(item["model"] == "fake-model" and item["seconds"] >= 0 for item in body["results"])
    assert fake_llm.calls_for("Ping") == 3
    assert len(fake_llm.calls) == 4  # three structured calls and one chat stream
    assert body["generation_left"] == 30 - 4  # one use per role
    assert "test-key" not in str(body)


def test_ai_check_reports_a_reason_for_every_failed_role(client, seeded, no_ai) -> None:
    body = client.post("/api/health/ai-check").json()
    assert [(item["role"], item["ok"], item["reason"]) for item in body["results"]] == [
        (role, False, "not_configured") for role in ("notes", "quiz", "review", "chat")
    ]
    assert "test-key" not in str(body)


def test_ai_check_reports_a_rate_limit(client, seeded, fake_llm, fast_backoff) -> None:
    from app.errors import AIRateLimitError

    fake_llm.answer("Ping", AIRateLimitError())
    fake_llm.chat_reply = "ok"
    results = {
        item["role"]: item for item in client.post("/api/health/ai-check").json()["results"]
    }
    assert results["notes"]["ok"] is False and results["notes"]["reason"] == "rate_limited"
    assert results["quiz"]["ok"] is False and results["review"]["ok"] is False
    assert results["chat"]["ok"] is True and results["chat"]["reason"] is None


def test_ai_check_counts_one_use_per_role(client, seeded, no_ai, settings_override) -> None:
    settings_override(daily_generate_limit=4)
    assert client.post("/api/health/ai-check").status_code == 200
    assert client.get("/api/health").json()["limits"]["generation_left"] == 0
    assert client.post("/api/topics/binary-search/generate").status_code == 429


def test_ai_check_stops_at_the_daily_limit(client, seeded, no_ai, settings_override) -> None:
    settings_override(daily_generate_limit=2)
    response = client.post("/api/health/ai-check")
    assert response.status_code == 429
    assert response.json()["code"] == "limit_reached"


def test_topics_and_lesson_without_any_ai(client, seeded, no_ai) -> None:
    topics = client.get("/api/topics").json()
    assert [topic["slug"] for topic in topics] == [
        "linear-search",
        "binary-search",
        "bubble-sort",
        "bst-insert-traversal",
    ]
    assert all(topic["content"]["lesson"] == "fallback" for topic in topics)
    assert all(topic["planned_date"] is None for topic in topics)
    assert all(topic["progress"]["level"] == "new" for topic in topics)

    response = client.get("/api/topics/binary-search/lesson")
    assert response.status_code == 200
    lesson = response.json()
    assert lesson["topic"]["slug"] == "binary-search"
    assert lesson["notes"]["title"] and lesson["notes"]["sections"] and lesson["notes"]["key_points"]
    steps = lesson["lesson"]["steps"]
    assert 10 <= len(steps) <= 60
    assert all(5 <= len(step["narration"]) <= 220 for step in steps)
    assert all(step["narration"].strip() == step["narration"] for step in steps)
    assert len(lesson["questions"]) == 5
    for question in lesson["questions"]:
        assert 0 <= question["correct_index"] <= 3 and len(question["options"]) == 4
    assert lesson["status"] == {"notes": "fallback", "lesson": "fallback", "questions": "fallback"}
    assert lesson["generated_by"]["lesson"] == "seed"
    assert set(lesson["content_ids"]) == {"notes", "lesson", "questions"}


def test_seed_narration_comes_from_the_tracer(client, seeded) -> None:
    from app.seed.load_seed import narration_from_fact
    from app.tracers.registry import get_tracer

    lesson = client.get("/api/topics/bubble-sort/lesson").json()["lesson"]
    tracer = get_tracer("bubble-sort")
    steps = tracer.trace(**tracer.default_inputs)
    assert len(lesson["steps"]) == len(steps)
    for index, (shown, traced) in enumerate(zip(lesson["steps"], steps)):
        assert shown["narration"] == narration_from_fact(traced["fact"], index, len(steps))
        assert shown["line"] == traced["line"] and shown["vars"] == traced["vars"]


def test_topic_detail_and_404(client, seeded) -> None:
    detail = client.get("/api/topics/bubble-sort").json()
    assert detail["slug"] == "bubble-sort"
    assert detail["content"]["questions"] == "fallback"
    assert client.get("/api/topics/nope").status_code == 404
    assert client.get("/api/topics/nope/lesson").status_code == 404
    assert client.get("/api/topics/nope/remedial").status_code == 404
    assert client.get("/api/topics/bubble-sort/remedial").status_code == 404


def test_lesson_404_before_generation(client, db) -> None:
    db.add(Topic(slug="linear-search", title="Linear Search", position=1, tracer_key="linear-search"))
    db.commit()
    assert client.get("/api/topics/linear-search/lesson").status_code == 404


def test_test_flow_marks_topic_weak(client, seeded, fake_llm) -> None:
    test = make_test(client, ["binary-search"])
    assert len(test["questions"]) == 5
    assert all("correct_index" not in question for question in test["questions"])

    response = client.post(f"/api/tests/{test['id']}/answers", json={"answers": wrong_answers(test)})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["score"] == 0.0 and result["total"] == 5 and result["correct"] == 0
    assert result["weak_topics"] == ["binary-search"]
    assert result["remedial"] == {"binary-search": "queued"}
    job_id = result["remedial_job_ids"]["binary-search"]
    assert wait_until_done(client, job_id)["status"] == "done"

    remedial = client.get("/api/topics/binary-search/remedial")
    assert remedial.status_code == 200
    body = remedial.json()
    assert body["status"] == "approved"
    assert body["model_used"] == "gemini/fake-model"
    assert [section["purpose"] for section in body["notes"]["sections"]] == [
        "misconception",
        "counter_example",
        "correct_idea",
    ]
    assert len(body["notes"]["check_questions"]) == 2

    performance = client.get("/api/performance").json()
    assert performance["weak_topics"] == ["binary-search"]
    row = next(row for row in performance["topics"] if row["slug"] == "binary-search")
    assert row["answers"] == 5 and row["score"] == 0.0 and row["is_weak"] is True
    topics = {topic["slug"]: topic for topic in client.get("/api/topics").json()}
    assert topics["binary-search"]["progress"]["level"] == "weak"
    assert topics["binary-search"]["content"]["remedial"] == "approved"


def test_all_correct_marks_topic_mastered(client, seeded) -> None:
    test = make_test(client, ["linear-search"])
    result = client.post(
        f"/api/tests/{test['id']}/answers", json={"answers": right_answers(test)}
    ).json()
    assert result["score"] == 1.0
    assert result["weak_topics"] == []
    assert result["mastered_topics"] == ["linear-search"]
    assert result["remedial"] == {}
    assert all(item["correct"] and item["explanation"] for item in result["results"])

    test2 = make_test(client, ["linear-search"])
    client.post(f"/api/tests/{test2['id']}/answers", json={"answers": right_answers(test2)})
    performance = client.get("/api/performance").json()
    assert performance["mastered_topics"] == ["linear-search"]
    assert performance["topics"][0]["answers"] == 10


def test_resubmitting_and_bad_answers_are_rejected(client, seeded) -> None:
    test = make_test(client, ["bubble-sort"])
    body = {"answers": right_answers(test)}
    assert client.post(f"/api/tests/{test['id']}/answers", json=body).status_code == 200
    assert client.post(f"/api/tests/{test['id']}/answers", json=body).status_code == 400
    assert client.post("/api/tests/9999/answers", json=body).status_code == 404

    test2 = make_test(client, ["bubble-sort"])
    answers = right_answers(test2)
    answers[0]["chosen_index"] = 7
    assert client.post(f"/api/tests/{test2['id']}/answers", json={"answers": answers}).status_code == 400
    answers[0]["chosen_index"] = 0
    answers.append(dict(answers[0]))
    assert client.post(f"/api/tests/{test2['id']}/answers", json={"answers": answers}).status_code == 400

    other = make_test(client, ["binary-search"])
    mixed = right_answers(test2) + [right_answers(other)[0]]
    assert client.post(f"/api/tests/{test2['id']}/answers", json={"answers": mixed}).status_code == 400
    assert client.post(f"/api/tests/{test2['id']}/answers", json={"answers": []}).status_code == 400


def test_test_over_unknown_topic_or_empty_quiz(client, seeded, db) -> None:
    assert client.post("/api/tests", json={"topic_slugs": ["nope"]}).status_code == 404
    db.add(Topic(slug="empty", title="Empty", position=9))
    db.commit()
    assert client.post("/api/tests", json={"topic_slugs": ["empty"]}).status_code == 400


def test_report_and_revert(client, seeded, db) -> None:
    lesson = client.get("/api/topics/bst-insert-traversal/lesson").json()
    content_id = lesson["content_ids"]["notes"]

    report = client.post(f"/api/content/{content_id}/report", json={"comment": "The summary is confusing."})
    assert report.status_code == 201
    assert report.json()["content_id"] == content_id
    assert db.query(MistakeReport).filter_by(content_id=content_id).count() == 1

    # Reverting a single-version content has nothing to go back to.
    assert client.post(f"/api/content/{content_id}/revert").status_code == 400

    # After a new version is saved, revert restores the version before it.
    approve_seed_content("bst-insert-traversal", title="Rewritten")
    assert client.get("/api/topics/bst-insert-traversal/lesson").json()["notes"]["title"] == "Rewritten"

    back = client.post(f"/api/content/{content_id}/revert")
    assert back.status_code == 200
    assert back.json()["status"] == "fallback"
    assert back.json()["version"] == 3
    assert back.json()["model_used"] == "seed"
    assert client.get("/api/topics/bst-insert-traversal/lesson").json()["notes"]["title"] == lesson["notes"]["title"]

    versions = (
        db.query(ContentVersion)
        .filter_by(content_id=content_id)
        .order_by(ContentVersion.version)
        .all()
    )
    assert [version.status for version in versions] == ["fallback", "approved", "fallback"]
    assert versions[1].model_used == "test"
    assert db.query(Content).filter_by(id=content_id).one().data["title"] == lesson["notes"]["title"]

    assert client.post(f"/api/content/{content_id}/report", json={"comment": "x"}).status_code == 400
    assert client.post("/api/content/9999/report", json={"comment": "x" * 10}).status_code == 404
    assert client.post("/api/content/9999/revert").status_code == 404


def test_revert_without_an_earlier_version_is_400(client, seeded, db) -> None:
    content_id = client.get("/api/topics/linear-search/lesson").json()["content_ids"]["questions"]
    with db.no_autoflush:
        db.query(ContentVersion).filter_by(content_id=content_id).delete()
        db.commit()
    assert client.post(f"/api/content/{content_id}/revert").status_code == 400


def test_validation_errors_are_400(client) -> None:
    assert client.post("/api/tests", json={}).status_code == 400
    assert client.post("/api/syllabus", json={"text": ""}).status_code == 400
    assert client.post("/api/syllabus", json={"text": "x" * 20_001}).status_code == 400
    assert client.post("/api/syllabus", json={"text": "arrays", "deadline": "not-a-date"}).status_code == 400
    assert client.post("/api/chat", json={"message": ""}).status_code == 400
    assert client.post("/api/chat", json={"message": "x" * 1001}).status_code == 400
    assert client.post("/api/chat", json={"message": "hi", "step": -1}).status_code == 400
    body = client.post("/api/tests", json={}).json()
    assert body["code"] == "invalid_input" and "detail" in body


def test_generate_limits_and_existing_content(client, seeded, no_ai) -> None:
    # Seed content is not approved, so this starts a job that falls back to the seed.
    started = client.post("/api/topics/binary-search/generate")
    assert started.status_code == 202, started.text
    job = wait_until_done(client, started.json()["job_id"])
    assert job["status"] == "done"
    assert client.get("/api/topics/binary-search/lesson").json()["status"]["lesson"] == "fallback"

    # A topic whose content is approved is returned as it is, with no AI call.
    approve_seed_content("bubble-sort", title="AI notes")
    exists = client.post("/api/topics/bubble-sort/generate")
    assert exists.status_code == 200
    assert exists.json()["status"] == "done"
    assert exists.json()["job_id"] is None
    assert exists.json()["content"]["notes"]["title"] == "AI notes"

    assert client.post("/api/topics/nope/generate").status_code == 404
    assert client.get("/api/jobs/9999").status_code == 404
    assert client.get("/api/jobs/9999/events").status_code == 404


def test_daily_limit_returns_429(client, seeded, no_ai, settings_override) -> None:
    settings_override(daily_generate_limit=1)
    assert client.post("/api/topics/binary-search/generate").status_code == 202
    assert client.post("/api/topics/linear-search/generate").status_code == 429
    assert client.get("/api/health").json()["limits"]["generation_left"] == 0


def test_job_conflict(client, seeded, fake_llm) -> None:
    fake_llm.delay = 0.05
    fake_llm.use_good_data("bubble-sort")
    first = client.post("/api/topics/bubble-sort/generate", json={"force": True})
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    assert first.json()["status"] == "queued"

    second = client.post("/api/topics/bubble-sort/generate", json={"force": True})
    assert second.status_code == 409

    job = wait_until_done(client, job_id)
    assert job["status"] == "done" and job["progress"] == 100
    events = jobs.manager.snapshot(job_id)[0]
    assert events[0]["stage"] == "queued"
    assert events[-1]["status"] == "done"
    assert [event["percent"] for event in events] == sorted(event["percent"] for event in events)


def test_daily_limit_is_shared_by_content_and_remedial(client, seeded, settings_override) -> None:
    settings_override(daily_generate_limit=1)
    limiter.check_generation()
    test = make_test(client, ["binary-search"])
    result = client.post(f"/api/tests/{test['id']}/answers", json={"answers": wrong_answers(test)}).json()
    assert result["remedial"] == {"binary-search": "skipped_limit"}
    assert result["weak_topics"] == ["binary-search"]


def test_models_use_the_single_demo_student(client, seeded, db) -> None:
    test = make_test(client, ["linear-search"])
    client.post(f"/api/tests/{test['id']}/answers", json={"answers": right_answers(test)})
    assert db.query(TestAttempt).one().student_id == STUDENT_ID
    assert db.query(Question).count() == 20
    assert content_service.question_count(db, 1) == 5


def test_cors_headers_on_success_and_error(client) -> None:
    origin = {"Origin": "http://localhost:3000"}
    ok = client.get("/api/health", headers=origin)
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    missing = client.get("/api/topics/nope", headers=origin)
    assert missing.status_code == 404
    assert missing.headers["access-control-allow-origin"] == "http://localhost:3000"
    other = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_oversized_body_is_400(client) -> None:
    response = client.post("/api/syllabus", content=b"x" * (300 * 1024), headers={"content-type": "application/json"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_input"


def test_legacy_demo_api_is_disabled_by_default(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("ENABLE_LEGACY_DEMO_API", raising=False)
    settings = Settings(_env_file=None)
    assert settings.enable_legacy_demo_api is False
