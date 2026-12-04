"""The content graph, driven by the fake model: approve, redo, fall back."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from app.db import SessionLocal
from app.errors import AIQuotaError, AIRateLimitError
from app.schemas.lesson import numbers_not_in_step
from app.services import content as content_service
from app.tracers.registry import get_tracer
from tests.fakes import good_outputs, make_question
from tests.test_api import approve_seed_content

TOPIC = "bubble-sort"


def run(slug: str = TOPIC) -> dict:
    return asyncio.run(content_service.generate_for_topic(slug))


def lesson(slug: str = TOPIC):
    with SessionLocal() as db:
        return content_service.lesson_payload(db, content_service.topic_by_slug(db, slug))


def blind_key(wrong: list[int]) -> list[int]:
    """For the fake model: its blind answer key disagrees on these indexes."""
    return list(wrong)


def test_approved_content_has_ai_narration_for_every_step(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    state = run()
    assert state["status"] == "approved" and state["outcome"] == "approved"

    payload = lesson()
    assert payload.status == {"notes": "approved", "lesson": "approved", "questions": "approved"}
    assert payload.generated_by == {
        "notes": "gemini/fake-model",
        "lesson": "gemini/fake-model",
        "questions": "gemini/fake-model",
    }
    assert payload.notes.title.endswith("(AI)")
    assert len(payload.questions) == 5

    tracer = get_tracer(TOPIC)
    traced = tracer.trace(**tracer.default_inputs)
    assert len(payload.lesson.steps) == len(traced)
    for shown, step in zip(payload.lesson.steps, traced):
        assert shown.narration is not None and shown.narration.startswith("AI: ")
        assert numbers_not_in_step(shown.narration, step) == set()


def test_steps_and_code_come_from_the_tracer_not_the_ai(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    run()
    tracer = get_tracer(TOPIC)
    traced = tracer.trace(**tracer.default_inputs)
    payload = lesson()
    assert payload.lesson.code == tracer.code
    for shown, step in zip(payload.lesson.steps, traced):
        assert shown.line == step["line"]
        assert shown.vars == step["vars"]
        assert json.loads(shown.view.model_dump_json()) == step["view"]
        assert shown.fact == step["fact"]


def test_ai_is_never_asked_for_steps(seeded, fake_llm) -> None:
    """The narration schema has one field: the sentences. Nothing about steps."""
    from app.schemas.lesson import NarrationOutput

    assert set(NarrationOutput.model_fields) == {"narrations"}
    fake_llm.use_good_data(TOPIC)
    run()
    narration_call = next(call for call in fake_llm.calls if call["schema"] == "NarrationOutput")
    user_text = str(narration_call["messages"][-1].content)
    assert "fact:" in user_text and "variables:" in user_text
    system_text = str(narration_call["messages"][0].content)
    assert "no line numbers" in system_text


def test_answer_check_removes_questions_the_blind_call_disagrees_on(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer("AnswerCheckOutput", blind_key([4]))
    state = run()
    assert state["status"] == "approved"
    assert state["checks"]["answers"] == {"kept": 4, "removed": [4]}
    payload = lesson()
    assert len(payload.questions) == 4
    assert fake_llm.calls_for("AnswerCheckOutput") == 1


def test_too_few_surviving_questions_asks_for_new_ones_once(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer(
        "AnswerCheckOutput",
        blind_key([1, 2, 3]),  # only 2 survive
        blind_key([]),  # the new set passes
    )
    state = run()
    assert state["status"] == "approved"
    assert fake_llm.calls_for("QuestionSet") == 2
    assert fake_llm.calls_for("AnswerCheckOutput") == 2
    assert len(lesson().questions) == 5


def test_still_too_few_questions_after_one_retry_falls_back(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer(
        "AnswerCheckOutput",
        blind_key([1, 2, 3]),
        blind_key([0, 2, 4]),
    )
    state = run()
    assert state["status"] == "fallback"
    assert fake_llm.calls_for("QuestionSet") == 2
    payload = lesson()
    assert payload.status["questions"] == "fallback"
    assert payload.generated_by["questions"] == "seed"
    assert len(payload.questions) == 5  # the seed quiz


def test_narration_with_invented_numbers_is_retried_once(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    good = good_outputs(TOPIC)["NarrationOutput"]["narrations"]
    bad = list(good)
    bad[2] = "The answer is 987654, so we stop here."
    fake_llm.answer("NarrationOutput", {"narrations": bad}, {"narrations": good})
    state = run()
    assert state["status"] == "approved"
    assert fake_llm.calls_for("NarrationOutput") == 2
    assert state["checks"]["narration_warnings"] == []
    assert lesson().lesson.steps[2].narration == good[2]


def test_narration_still_wrong_after_the_retry_falls_back(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    good = good_outputs(TOPIC)["NarrationOutput"]["narrations"]
    bad = list(good)
    bad[2] = "The answer is 987654, so we stop here."
    fake_llm.answer("NarrationOutput", {"narrations": bad})  # always wrong
    state = run()
    assert state["status"] == "fallback"
    assert fake_llm.calls_for("NarrationOutput") == 2
    assert lesson().status["lesson"] == "fallback"


def test_review_rejection_redo_only_the_failed_part(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer(
        "ReviewOutput",
        {"notes_ok": False, "narration_ok": True, "issues": ["The notes get the complexity wrong."]},
        {"notes_ok": True, "narration_ok": True, "issues": []},
    )
    state = run()
    assert state["status"] == "approved"
    assert fake_llm.calls_for("Notes") == 2
    assert fake_llm.calls_for("NarrationOutput") == 1
    assert fake_llm.calls_for("QuestionSet") == 1
    assert fake_llm.calls_for("AnswerCheckOutput") == 1


def test_review_keeps_rejecting_until_max_retries_then_falls_back(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer(
        "ReviewOutput",
        {"notes_ok": True, "narration_ok": False, "issues": ["The narration does not match."]},
    )
    state = run()
    assert state["status"] == "fallback"
    # One first try plus MAX_RETRIES (2) redos.
    assert fake_llm.calls_for("ReviewOutput") == 3
    assert fake_llm.calls_for("NarrationOutput") == 3
    assert fake_llm.calls_for("Notes") == 1
    assert lesson().status["lesson"] == "fallback"


def test_no_ai_at_all_falls_back_to_the_seed(seeded, no_ai) -> None:
    state = run()
    assert state["status"] == "fallback" and state["outcome"] == "fallback"
    payload = lesson()
    assert payload.status == {"notes": "fallback", "lesson": "fallback", "questions": "fallback"}
    assert payload.generated_by["notes"] == "seed"
    tracer = get_tracer(TOPIC)
    assert len(payload.lesson.steps) == len(tracer.trace(**tracer.default_inputs))


def test_quota_error_falls_back_to_the_seed(seeded, fake_llm) -> None:
    for schema in ("Notes", "NarrationOutput", "QuestionSet"):
        fake_llm.answer(schema, AIQuotaError())
    state = run()
    assert state["status"] == "fallback"
    assert lesson().status["notes"] == "fallback"


def test_fallback_reports_why_the_ai_failed(seeded, fake_llm, fast_backoff) -> None:
    for schema in ("Notes", "NarrationOutput", "QuestionSet"):
        fake_llm.answer(schema, AIRateLimitError())
    state = run()
    assert state["status"] == "fallback"
    assert state["reason"] == "rate_limited"


def test_fallback_after_invalid_output_is_reported_as_such(
    seeded, fake_llm, settings_override
) -> None:
    settings_override(max_retries=0)
    for schema in ("Notes", "NarrationOutput", "QuestionSet"):
        fake_llm.answer(schema, {"title": "Too thin"})
    state = run()
    assert state["status"] == "fallback"
    assert state["reason"] == "invalid_output"


def test_fallback_is_logged_once_with_the_error_class(
    seeded, fake_llm, fast_backoff, caplog
) -> None:
    for schema in ("Notes", "NarrationOutput", "QuestionSet"):
        fake_llm.answer(schema, AIRateLimitError())
    with caplog.at_level(logging.WARNING, logger="app.content"):
        run()
    lines = [record.getMessage() for record in caplog.records if record.name == "app.content"]
    assert len(lines) == 1
    assert "AIQuotaError" in lines[0] and TOPIC in lines[0]
    assert "test-key" not in lines[0]


def test_forced_regeneration_that_fails_keeps_the_approved_content(seeded, fake_llm) -> None:
    approve_seed_content(TOPIC, title="Approved earlier")
    for schema in ("Notes", "NarrationOutput", "QuestionSet"):
        fake_llm.answer(schema, AIQuotaError())
    state = run()
    assert state["status"] == "fallback" and state["outcome"] == "kept_approved"
    payload = lesson()
    assert payload.status["notes"] == "approved"
    assert payload.notes.title == "Approved earlier"


def test_invalid_ai_output_is_sent_back_with_feedback(seeded, fake_llm, settings_override) -> None:
    settings_override(max_retries=1)
    fake_llm.use_good_data(TOPIC)
    good = good_outputs(TOPIC)["Notes"]
    fake_llm.answer("Notes", {"title": "Too thin"}, good)
    state = run()
    assert state["status"] == "approved"
    notes_calls = [call for call in fake_llm.calls if call["schema"] == "Notes"]
    assert len(notes_calls) == 2
    feedback = str(notes_calls[1]["messages"][-1].content)
    assert "sections" in feedback  # the validator's message, sent back to the model


def test_output_that_never_validates_falls_back(seeded, fake_llm, settings_override) -> None:
    settings_override(max_retries=1)
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer("Notes", {"title": "Too thin"})
    state = run()
    assert state["status"] == "fallback"
    assert fake_llm.calls_for("Notes") == 4  # (1 + 1 validation tries) x (1 + 1 graph redos)
    assert lesson().status["notes"] == "fallback"


def test_narration_of_the_wrong_length_is_rejected(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    fake_llm.answer("NarrationOutput", {"narrations": ["Only one sentence here."]})
    state = run()
    assert state["status"] == "fallback"
    assert lesson().status["lesson"] == "fallback"


def test_questions_must_have_four_different_options(seeded, fake_llm) -> None:
    fake_llm.use_good_data(TOPIC)
    questions = good_outputs(TOPIC)["QuestionSet"]["questions"]
    broken = [dict(question) for question in questions]
    broken[0] = make_question("Which statement about bubble sort is true?")
    broken[0]["options"][1]["text"] = broken[0]["options"][0]["text"]
    fake_llm.answer("QuestionSet", {"questions": broken})
    state = run()
    assert state["status"] == "fallback"
    assert lesson().status["questions"] == "fallback"


def test_topic_without_a_tracer_gets_notes_and_questions_only(seeded, fake_llm, db) -> None:
    from app.models import Topic

    db.add(Topic(slug="two-pointers", title="Two Pointers", position=5))
    db.commit()
    fake_llm.use_good_data(TOPIC)
    state = run("two-pointers")
    assert state["status"] == "approved"
    assert fake_llm.calls_for("NarrationOutput") == 0
    with SessionLocal() as session:
        payload = content_service.lesson_payload(
            session, content_service.topic_by_slug(session, "two-pointers")
        )
    assert payload.lesson is None
    assert payload.notes is not None and len(payload.questions) == 5


def test_no_seed_and_no_ai_raises_a_clear_error(db, no_ai) -> None:
    from app.errors import NoFallbackError
    from app.models import Topic

    db.add(Topic(slug="custom", title="Custom", position=1, tracer_key="linear-search"))
    db.commit()
    with pytest.raises(NoFallbackError):
        run("custom")
