"""Notes as JSON (note JSON version 2): builder, safety check and endpoints."""

from __future__ import annotations

import copy
import json

import pytest

from app import notejson
from app.db import SessionLocal
from app.models import STUDENT_ID, Topic, TopicPerformance
from app.services import content as content_service
from tests.fakes import remedial_outputs


def _lesson(slug: str):
    with SessionLocal() as db:
        topic = db.query(Topic).filter_by(slug=slug).one()
        return content_service.lesson_payload(db, topic)


def _walk(nodes):
    for node in nodes:
        yield node
        if isinstance(node, dict):
            yield from _walk(node.get("children") or [])
            if "fallback" in node:
                yield from _walk([node["fallback"]])


def test_topic_note_is_valid_version_2(seeded) -> None:
    note = notejson.build_topic_note(_lesson("binary-search"))
    assert note["version"] == 2
    assert notejson.verify_note(note) == []
    notejson.NoteDocument.model_validate(note)
    assert note["links"] and note["css"]
    ids = {n["attrs"]["id"] for n in _walk(note["body"]) if isinstance(n, dict) and n.get("attrs", {}).get("id")}
    assert {t["id"] for t in note["topics"]} <= ids
    assert note["topics"][0]["id"] == "topic1-start"


def test_topic_note_embeds_the_animation_with_a_fallback(seeded) -> None:
    note = notejson.build_topic_note(_lesson("bubble-sort"))
    animations = [n for n in _walk(note["body"]) if isinstance(n, dict) and "animation" in n]
    assert len(animations) == 1
    assert animations[0]["animation"]["slug"] == "bubble-sort"
    assert animations[0]["animation"]["steps"] > 3
    assert animations[0]["fallback"]["tag"] == "p"


def test_topic_note_has_code_and_practice_questions(seeded) -> None:
    note = notejson.build_topic_note(_lesson("linear-search"))
    text = json.dumps(note)
    assert "Practice questions" in text
    assert text.count("Show answer") == 5
    assert "def linear_search" in text or "linear" in text.lower()


def test_ai_text_is_always_a_text_node(seeded) -> None:
    """Even markup-looking text in the notes stays plain text."""
    lesson = _lesson("binary-search")
    lesson.notes.sections[0].body = "Use <script>alert(1)</script> and <b>bold</b>.\n\nSecond paragraph."
    note = notejson.build_topic_note(lesson)
    assert notejson.verify_note(note) == []
    tags = {n["tag"] for n in _walk(note["body"]) if isinstance(n, dict) and "tag" in n}
    assert "script" not in tags and "b" not in tags
    assert "<script>" in json.dumps(note)  # kept as visible text, never as an element


def test_empty_example_is_left_out(seeded) -> None:
    lesson = _lesson("binary-search")
    lesson.notes.sections[0].example = "   "
    note = notejson.build_topic_note(lesson)
    assert notejson.verify_note(note) == []


def test_priority_follows_the_level(seeded) -> None:
    assert notejson.priority_for("weak") == "red"
    assert notejson.priority_for("learning") == "yellow"
    assert notejson.priority_for("new") == "black"
    assert notejson.priority_for("mastered") == "black"
    note = notejson.build_topic_note(_lesson("binary-search"), level="weak")
    assert note["topics"][0]["priority"] == "red"


def test_question_bank_groups_by_difficulty(seeded) -> None:
    bank = notejson.build_question_bank(_lesson("binary-search"))
    assert notejson.verify_note(bank) == []
    assert bank["title"].startswith("Question bank")
    assert all(t["id"].startswith("q-") for t in bank["topics"])
    assert json.dumps(bank).count("Show answer") == 5


def test_missing_content_raises(db) -> None:
    from app.schemas.notes import LessonOut, TopicRef

    empty = LessonOut(topic=TopicRef(slug="x", title="X"))
    with pytest.raises(ValueError):
        notejson.build_topic_note(empty)
    with pytest.raises(ValueError):
        notejson.build_question_bank(empty)


# --- the safety check ---------------------------------------------------------


@pytest.fixture
def good_note(seeded) -> dict:
    return notejson.build_topic_note(_lesson("binary-search"))


def _with_node(note: dict, node: dict) -> dict:
    bad = copy.deepcopy(note)
    bad["body"][1]["children"].append(node)
    return bad


@pytest.mark.parametrize(
    "node, expected",
    [
        ({"tag": "script", "text": "alert(1)"}, "not allowed"),
        ({"tag": "style", "text": "p{}"}, "not allowed"),
        ({"tag": "p", "attrs": {"onclick": "x()"}, "text": "hi"}, "event handler"),
        ({"tag": "p", "attrs": {"style": "color:red"}, "text": "hi"}, "not allowed"),
        ({"tag": "a", "attrs": {"href": "javascript:alert(1)"}, "text": "hi"}, "https"),
        ({"svg": "<svg></svg>"}, "svg nodes are not allowed"),
        ({"tag": "p", "text": "a", "children": ["b"]}, "not both"),
        ({"animation": {"slug": "Bad Slug"}, "fallback": {"tag": "p", "text": "x"}}, "valid slug"),
        ({"animation": {"slug": "ok"}}, "fallback"),
        ({"tag": "p", "bogus": 1, "text": "x"}, "unknown node keys"),
    ],
)
def test_verify_rejects_unsafe_nodes(good_note: dict, node: dict, expected: str) -> None:
    issues = notejson.verify_note(_with_node(good_note, node))
    assert any(expected in issue for issue in issues), issues


def test_verify_rejects_bad_documents(good_note: dict) -> None:
    for change, expected in [
        ({"version": 3}, "version"),
        ({"title": ""}, "title"),
        ({"links": ["http://example.com/a.css"]}, "https"),
        ({"css": "@import url(x);"}, "@import"),
        ({"topics": [{"id": "nope", "title": "t", "priority": "black"}]}, "no element"),
        ({"topics": [{"id": "key-points", "title": "t", "priority": "pink"}]}, "priority"),
    ]:
        bad = {**good_note, **change}
        assert any(expected in issue for issue in notejson.verify_note(bad)), change


def test_verify_rejects_duplicate_ids(good_note: dict) -> None:
    bad = _with_node(good_note, {"tag": "p", "attrs": {"id": "key-points"}, "text": "x"})
    assert any("used twice" in issue for issue in notejson.verify_note(bad))


# --- endpoints ----------------------------------------------------------------


def test_note_endpoint(client, seeded) -> None:
    response = client.get("/api/topics/binary-search/note")
    assert response.status_code == 200, response.text
    note = response.json()
    assert note["version"] == 2 and note["body"]
    assert notejson.verify_note(note) == []


def test_note_endpoint_uses_the_weak_colour(client, seeded) -> None:
    with SessionLocal() as db:
        topic = db.query(Topic).filter_by(slug="binary-search").one()
        db.add(TopicPerformance(student_id=STUDENT_ID, topic_id=topic.id, answers=5, score=0.2, is_weak=True))
        db.commit()
    note = client.get("/api/topics/binary-search/note").json()
    assert note["topics"][0]["priority"] == "red"


def test_question_bank_endpoint(client, seeded) -> None:
    response = client.get("/api/topics/bst-insert-traversal/question-bank")
    assert response.status_code == 200
    assert response.json()["title"].startswith("Question bank")


def test_note_endpoints_return_404_without_content(client) -> None:
    client.post("/api/syllabus", json={"text": "Unit 1: Searching\n- Linear search"})
    assert client.get("/api/topics/linear-search/note").status_code == 404
    assert client.get("/api/topics/linear-search/question-bank").status_code == 404
    assert client.get("/api/topics/linear-search/remedial/note").status_code == 404
    assert client.get("/api/topics/does-not-exist/note").status_code == 404


def test_remedial_note_endpoint(client, seeded) -> None:
    content_service.persist_remedial(
        "binary-search", remedial_outputs()["RemedialNotes"], status="approved", model_used="fake-model"
    )
    response = client.get("/api/topics/binary-search/remedial/note")
    assert response.status_code == 200, response.text
    note = response.json()
    assert notejson.verify_note(note) == []
    assert all(t["priority"] == "red" for t in note["topics"])
    assert note["topics"][-1]["id"] == "practice"
    assert json.dumps(note).count("Show answer") == 2


# --- generate_all --only ------------------------------------------------------


def test_generate_all_only_rejects_unknown_topics(monkeypatch, capsys) -> None:
    from app import generate_all

    monkeypatch.setattr("sys.argv", ["generate_all", "--only", "nope"])
    with pytest.raises(SystemExit) as stop:
        generate_all.main()
    assert stop.value.code == 2
    assert "unknown topic: nope" in capsys.readouterr().err


def test_generate_all_only_runs_just_that_topic(monkeypatch, seeded) -> None:
    from app import generate_all

    seen: list[list[str]] = []

    async def fake_generate_all(slugs: list[str]) -> dict[str, str]:
        seen.append(slugs)
        return {slug: "approved" for slug in slugs}

    monkeypatch.setattr(generate_all, "generate_all", fake_generate_all)
    monkeypatch.setattr(generate_all, "load_seed", lambda: None)
    monkeypatch.setattr("sys.argv", ["generate_all", "--only", "bubble-sort"])
    generate_all.main()
    assert seen == [["bubble-sort"]]
