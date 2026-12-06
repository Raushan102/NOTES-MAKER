"""Tests for per-user structured notes, versioning and reading progress."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.schemas.note_hierarchy import NoteSyllabusPlan, NoteUnitPlan, NoteTopicPlan


USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def authenticate(user_id: str) -> None:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": user_id, "email": f"{user_id}@example.com", "role": "authenticated"
    }


@pytest.fixture
def parsed_plan(monkeypatch):
    from app.routes import note_hierarchy

    async def fake_call(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1: Introduction", topics=[
                NoteTopicPlan(title="Raster Graphics", subtopics=[
                    NoteTopicPlan(title="Resolution"),
                    NoteTopicPlan(title="Frame Buffer"),
                ]),
                NoteTopicPlan(title="Vector Graphics"),
            ]),
            NoteUnitPlan(title="Unit 2: Transformations", topics=[
                NoteTopicPlan(title="Translation"),
            ]),
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", fake_call)


def create_note(client, title="Computer Graphics"):
    response = client.post("/api/notes", json={
        "title": title,
        "note_data": {"metadata": {"subject": "Computer Graphics", "language": "en"}},
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_syllabus_builds_nested_pending_tree_and_reuses_unchanged_topics(client, parsed_plan):
    authenticate(USER_A)
    note_id = create_note(client)
    first = client.post(f"/api/notes/{note_id}/syllabus", json={
        "text": "Unit 1: Introduction\n- Raster Graphics\n- Resolution\n- Frame Buffer"
    })
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["syllabus"]["version"] == 1
    assert len(body["units"]) == 2
    raster = body["units"][0]["topics"][0]
    assert raster["title"] == "Raster Graphics"
    assert raster["generation"]["status"] == "pending"
    assert [item["title"] for item in raster["subtopics"]] == ["Resolution", "Frame Buffer"]

    raster_id = raster["topic_id"]
    saved = client.put(
        f"/api/notes/{note_id}/topics/{raster_id}/content",
        json={"expected_version": 0, "content": {"introduction": "Raster notes."}},
    )
    assert saved.status_code == 200
    assert saved.json()["version"] == 1

    second = client.post(f"/api/notes/{note_id}/syllabus", json={
        "text": "Updated syllabus with Raster Graphics still included."
    })
    assert second.status_code == 201, second.text
    reused = second.json()["units"][0]["topics"][0]
    assert reused["topic_id"] == raster_id
    assert reused["generation"]["status"] == "completed"
    assert reused["generation"]["content_version"] == 1
    historical = client.get(f"/api/notes/{note_id}/structure?version=1")
    assert historical.status_code == 200
    assert historical.json()["syllabus"]["version"] == 1
    assert historical.json()["units"][0]["topics"][0]["topic_id"] == raster_id
    old_source = client.get(f"/api/notes/{note_id}/syllabus-versions/1")
    assert old_source.status_code == 200
    assert "Unit 1: Introduction" in old_source.json()["raw_text"]


def test_two_subject_notes_for_same_user_keep_independent_hierarchies(client, monkeypatch):
    from app.routes import note_hierarchy

    plans = [
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="English Unit", topics=[
                NoteTopicPlan(title="Grammar"),
                NoteTopicPlan(title="Comprehension"),
            ])
        ]),
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Hindi Unit", topics=[
                NoteTopicPlan(title="व्याकरण"),
                NoteTopicPlan(title="गद्य"),
            ])
        ]),
    ]
    calls = []

    async def parse_for_note(*_args, **_kwargs):
        result = plans[len(calls)]
        calls.append(result)
        return result

    monkeypatch.setattr(note_hierarchy, "call_structured", parse_for_note)
    authenticate(USER_A)
    english = client.post("/api/notes", json={
        "title": "English",
        "subject": "English",
        "language": "en",
    })
    hindi = client.post("/api/notes", json={
        "title": "Hindi",
        "subject": "Hindi",
        "language": "hi",
    })
    assert english.status_code == 201
    assert hindi.status_code == 201
    english_id, hindi_id = english.json()["id"], hindi.json()["id"]

    english_syllabus = client.post(
        f"/api/notes/{english_id}/syllabus",
        json={"text": "Unit 1: English Grammar and Comprehension"},
    )
    hindi_syllabus = client.post(
        f"/api/notes/{hindi_id}/syllabus",
        json={"text": "इकाई 1: हिंदी व्याकरण और गद्य"},
    )
    assert english_syllabus.status_code == 201, english_syllabus.text
    assert hindi_syllabus.status_code == 201, hindi_syllabus.text

    english_tree = client.get(f"/api/notes/{english_id}/structure").json()
    hindi_tree = client.get(f"/api/notes/{hindi_id}/structure").json()
    assert [topic["title"] for topic in english_tree["units"][0]["topics"]] == [
        "Grammar", "Comprehension"
    ]
    assert [topic["title"] for topic in hindi_tree["units"][0]["topics"]] == [
        "व्याकरण", "गद्य"
    ]
    assert english_tree["units"][0]["unit_id"] != hindi_tree["units"][0]["unit_id"]


def test_private_guided_lesson_includes_only_registered_algorithm_traces(client, monkeypatch):
    from app.routes import note_hierarchy

    async def binary_search_plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Searching", topics=[
                NoteTopicPlan(title="Binary Search"),
                NoteTopicPlan(title="Conceptual Search Methods"),
            ])
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", binary_search_plan)
    authenticate(USER_A)
    note = client.post("/api/notes", json={
        "title": "Algorithms",
        "subject": "Computer Science",
        "language": "en",
    })
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    syllabus = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Searching: Binary Search and Conceptual Search Methods"},
    )
    assert syllabus.status_code == 201, syllabus.text
    binary_id = syllabus.json()["units"][0]["topics"][0]["topic_id"]
    concept_id = syllabus.json()["units"][0]["topics"][1]["topic_id"]

    for topic_id in (binary_id, concept_id):
        saved = client.put(
            f"/api/notes/{note_id}/topics/{topic_id}/content",
            json={
                "expected_version": 0,
                "content": {
                    "notes": {
                        "title": "Search methods",
                        "sections": [{
                            "heading": "Overview",
                            "body": "This section explains how the search method works.",
                            "example": "Consider a sorted list of values.",
                        }],
                        "key_points": ["Search strategies depend on the data."],
                    }
                },
            },
        )
        assert saved.status_code == 200, saved.text

    binary_lesson = client.get(
        f"/api/notes/{note_id}/topics/{binary_id}/lesson"
    )
    assert binary_lesson.status_code == 200, binary_lesson.text
    trace = binary_lesson.json()["lesson"]["trace"]
    assert trace["title"] == "Binary Search"
    assert trace["code"]
    assert trace["steps"]
    assert all(step["view"]["type"] == "array" for step in trace["steps"])

    concept_lesson = client.get(
        f"/api/notes/{note_id}/topics/{concept_id}/lesson"
    )
    assert concept_lesson.status_code == 200, concept_lesson.text
    assert concept_lesson.json()["lesson"]["trace"] is None


def test_duplicate_topic_titles_in_different_units_remain_separate(client, monkeypatch):
    from app.routes import note_hierarchy

    async def duplicate_title_plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit A", topics=[NoteTopicPlan(title="Introduction")]),
            NoteUnitPlan(title="Unit B", topics=[NoteTopicPlan(title="Introduction")]),
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", duplicate_title_plan)
    authenticate(USER_A)
    note_id = create_note(client)
    response = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Two units both contain an Introduction topic."},
    )
    assert response.status_code == 201, response.text
    first_id = response.json()["units"][0]["topics"][0]["topic_id"]
    second_id = response.json()["units"][1]["topics"][0]["topic_id"]
    assert first_id != second_id


def test_topic_content_versions_use_compare_and_swap(client, parsed_plan):
    authenticate(USER_A)
    note_id = create_note(client)
    created = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Unit 1: Topics"})
    topic_id = created.json()["units"][0]["topics"][0]["topic_id"]

    first = client.put(f"/api/notes/{note_id}/topics/{topic_id}/content", json={
        "expected_version": 0, "content": {"body": "Version one"}
    })
    assert first.status_code == 200
    stale = client.put(f"/api/notes/{note_id}/topics/{topic_id}/content", json={
        "expected_version": 0, "content": {"body": "Stale overwrite"}
    })
    assert stale.status_code == 409
    history = client.get(f"/api/notes/{note_id}/topics/{topic_id}/versions")
    assert [row["version"] for row in history.json()] == [1]


def test_reading_progress_is_private_and_evented(client, parsed_plan):
    authenticate(USER_A)
    note_id = create_note(client)
    created = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Unit 1: Topics"})
    topic_id = created.json()["units"][0]["topics"][0]["topic_id"]

    updated = client.put(f"/api/notes/{note_id}/topics/{topic_id}/reading-progress", json={
        "percentage": 60, "last_section_id": "section-2"
    })
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert updated.json()["percentage"] == 60
    summary = client.get(f"/api/notes/{note_id}/structure").json()["progress_summary"]
    assert summary["total_topics"] == 5
    assert summary["reading_completed_topics"] == 0
    assert summary["average_reading_percentage"] == 12.0
    events = client.get(f"/api/notes/{note_id}/reading-events")
    assert events.status_code == 200
    assert len(events.json()) == 1
    assert events.json()[0]["percentage"] == 60

    authenticate(USER_B)
    assert client.get(f"/api/notes/{note_id}/structure").status_code == 404
    assert client.get(f"/api/notes/{note_id}/reading-progress").status_code == 404
    assert client.put(f"/api/notes/{note_id}/topics/{topic_id}/reading-progress", json={
        "percentage": 100
    }).status_code == 404


def test_notes_and_syllabus_routes_require_authentication(client):
    assert client.get("/api/notes").status_code == 401



def test_stable_topic_keys_support_non_latin_titles():
    from app.routes.note_hierarchy import _stable_key

    hindi = _stable_key("रास्टर ग्राफिक्स")
    english = _stable_key("Raster Graphics")
    assert hindi != english
    assert hindi != "topic"
    assert _stable_key("  Raster Graphics  ") == english
    # Equal titles in different units or under different parents must remain
    # separate topic identities rather than being merged by title alone.
    assert _stable_key("Introduction", scope_key="unit:1") != _stable_key(
        "Introduction", scope_key="unit:2"
    )
    assert _stable_key("Examples", scope_key="topic:raster") != _stable_key(
        "Examples", scope_key="topic:vector"
    )



def test_reading_progress_rejects_inconsistent_status_percentage():
    from pydantic import ValidationError
    from app.schemas.note_hierarchy import NoteReadingProgressUpdate

    with pytest.raises(ValidationError):
        NoteReadingProgressUpdate(percentage=45, status="completed")
    with pytest.raises(ValidationError):
        NoteReadingProgressUpdate(percentage=20, status="not_started")
    with pytest.raises(ValidationError):
        NoteReadingProgressUpdate(percentage=100, status="in_progress")


def test_reading_progress_accepts_consistent_status_percentage():
    from app.schemas.note_hierarchy import NoteReadingProgressUpdate

    assert NoteReadingProgressUpdate(percentage=0, status="not_started")
    assert NoteReadingProgressUpdate(percentage=45, status="in_progress")
    assert NoteReadingProgressUpdate(percentage=100, status="completed")
    # Status may be omitted because the route derives it from the percentage.
    assert NoteReadingProgressUpdate(percentage=100, status=None)


def test_syllabus_plan_strips_titles_and_rejects_blank_titles():
    from pydantic import ValidationError

    plan = NoteSyllabusPlan(units=[
        NoteUnitPlan(title=" Unit 1 ", topics=[NoteTopicPlan(title=" Raster ")])
    ])
    assert plan.units[0].title == "Unit 1"
    assert plan.units[0].topics[0].title == "Raster"
    with pytest.raises(ValidationError):
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="   ")])
        ])


def test_duplicate_sibling_titles_get_distinct_topic_ids(client, monkeypatch):
    from app.routes import note_hierarchy

    async def duplicate_siblings(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit A", topics=[
                NoteTopicPlan(title="Examples"),
                NoteTopicPlan(title="Examples"),
            ]),
            NoteUnitPlan(title="Unit A", topics=[
                NoteTopicPlan(title="Examples"),
            ]),
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", duplicate_siblings)
    authenticate(USER_A)
    note_id = create_note(client)
    response = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Repeated examples in separate sections."},
    )
    assert response.status_code == 201, response.text
    ids = [
        topic["topic_id"]
        for unit in response.json()["units"]
        for topic in unit["topics"]
    ]
    assert len(ids) == 3
    assert len(set(ids)) == 3


def test_reordering_unique_units_preserves_topic_identity(client, monkeypatch):
    from app.routes import note_hierarchy

    plans = [
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Algebra", topics=[NoteTopicPlan(title="Equations")]),
            NoteUnitPlan(title="Geometry", topics=[NoteTopicPlan(title="Triangles")]),
        ]),
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Geometry", topics=[NoteTopicPlan(title="Triangles")]),
            NoteUnitPlan(title="Algebra", topics=[NoteTopicPlan(title="Equations")]),
        ]),
    ]
    calls = {"count": 0}

    async def reordered(*_args, **_kwargs):
        result = plans[min(calls["count"], 1)]
        calls["count"] += 1
        return result

    monkeypatch.setattr(note_hierarchy, "call_structured", reordered)
    authenticate(USER_A)
    note_id = create_note(client)
    first = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "First structure"})
    assert first.status_code == 201, first.text
    first_ids = {
        unit["title"]: unit["topics"][0]["topic_id"]
        for unit in first.json()["units"]
    }
    second = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Reordered structure"})
    assert second.status_code == 201, second.text
    second_ids = {
        unit["title"]: unit["topics"][0]["topic_id"]
        for unit in second.json()["units"]
    }
    assert second_ids == first_ids


def test_historical_structure_does_not_show_content_from_later_syllabus(client, monkeypatch):
    from app.routes import note_hierarchy

    plans = [
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Vectors")]),
        ]),
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Vectors")]),
        ]),
    ]
    calls = {"count": 0}

    async def versioned_plans(*_args, **_kwargs):
        result = plans[min(calls["count"], 1)]
        calls["count"] += 1
        return result

    monkeypatch.setattr(note_hierarchy, "call_structured", versioned_plans)
    authenticate(USER_A)
    note_id = create_note(client)
    first = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Version one"})
    assert first.status_code == 201, first.text
    topic_id = first.json()["units"][0]["topics"][0]["topic_id"]

    second = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Version two"})
    assert second.status_code == 201, second.text
    saved = client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={"expected_version": 0, "content": {"body": "Created for version two"}},
    )
    assert saved.status_code == 200, saved.text

    current = client.get(f"/api/notes/{note_id}/structure")
    historical = client.get(f"/api/notes/{note_id}/structure?version=1")
    assert current.status_code == 200
    assert historical.status_code == 200
    assert current.json()["units"][0]["topics"][0]["content"] == {
        "body": "Created for version two"
    }
    historical_topic = historical.json()["units"][0]["topics"][0]
    assert historical_topic["content"] is None
    assert historical_topic["generation"]["status"] == "pending"
    assert historical_topic["generation"]["content_version"] == 0
    assert historical.json()["progress_summary"]["completed_topics"] == 0
    assert historical.json()["progress_summary"]["pending_topics"] == 1


def test_unchanged_child_keeps_identity_when_parent_title_changes(client, monkeypatch):
    from app.routes import note_hierarchy

    plans = [
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Graphics", topics=[
                NoteTopicPlan(title="Raster Graphics", subtopics=[
                    NoteTopicPlan(title="Rasterization"),
                ]),
            ]),
        ]),
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Graphics", topics=[
                NoteTopicPlan(title="Raster Image Representation", subtopics=[
                    NoteTopicPlan(title="Rasterization"),
                ]),
            ]),
        ]),
    ]
    calls = {"count": 0}

    async def renamed_parent(*_args, **_kwargs):
        result = plans[min(calls["count"], 1)]
        calls["count"] += 1
        return result

    monkeypatch.setattr(note_hierarchy, "call_structured", renamed_parent)
    authenticate(USER_A)
    note_id = create_note(client)
    first = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Original parent"})
    assert first.status_code == 201, first.text
    first_child_id = first.json()["units"][0]["topics"][0]["subtopics"][0]["topic_id"]

    second = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Renamed parent"})
    assert second.status_code == 201, second.text
    second_child_id = second.json()["units"][0]["topics"][0]["subtopics"][0]["topic_id"]
    assert second_child_id == first_child_id


def test_saved_instructions_are_included_in_syllabus_parse_context(client, monkeypatch):
    from app.routes import note_hierarchy

    captured = {}

    async def capture_prompt(*args, **_kwargs):
        captured["user_message"] = args[2]
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Basics")]),
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", capture_prompt)
    authenticate(USER_A)
    note_id = create_note(client)
    response = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={
            "text": "Unit 1: Basics",
            "instructions": {"language": "Hindi", "explanation_style": "simple"},
        },
    )
    assert response.status_code == 201, response.text
    assert '"language": "Hindi"' in captured["user_message"]
    assert '"explanation_style": "simple"' in captured["user_message"]


def test_syllabus_instructions_are_size_limited():
    from pydantic import ValidationError
    from app.schemas.note_hierarchy import NoteSyllabusCreate

    with pytest.raises(ValidationError):
        NoteSyllabusCreate(text="Unit 1", instructions={"style": "x" * 10_001})


def test_archived_topic_cannot_be_saved_as_current_content(client, monkeypatch):
    from app.routes import note_hierarchy

    plans = [
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Old topic")]),
        ]),
        NoteSyllabusPlan(units=[
            NoteUnitPlan(title="Unit 1", topics=[NoteTopicPlan(title="Replacement topic")]),
        ]),
    ]
    calls = {"count": 0}

    async def changed_syllabus(*_args, **_kwargs):
        result = plans[min(calls["count"], 1)]
        calls["count"] += 1
        return result

    monkeypatch.setattr(note_hierarchy, "call_structured", changed_syllabus)
    authenticate(USER_A)
    note_id = create_note(client)
    first = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "Old syllabus"})
    assert first.status_code == 201, first.text
    old_topic_id = first.json()["units"][0]["topics"][0]["topic_id"]

    second = client.post(f"/api/notes/{note_id}/syllabus", json={"text": "New syllabus"})
    assert second.status_code == 201, second.text
    rejected = client.put(
        f"/api/notes/{note_id}/topics/{old_topic_id}/content",
        json={"expected_version": 0, "content": {"body": "Should not be current"}},
    )
    assert rejected.status_code == 409


def test_syllabus_prompt_preserves_repeated_entries():
    from app.routes.note_hierarchy import NOTE_SYLLABUS_SYSTEM

    assert "preserve repeated topic titles" in NOTE_SYLLABUS_SYSTEM.lower()
    assert "do not merge separate syllabus entries" in NOTE_SYLLABUS_SYSTEM.lower()



def test_private_topic_quiz_hides_answer_key_and_is_owner_scoped(client, parsed_plan):
    authenticate(USER_A)
    note_id = create_note(client)
    created = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Unit 1: Raster Graphics"},
    )
    assert created.status_code == 201, created.text
    topic_id = created.json()["units"][0]["topics"][0]["topic_id"]

    quiz = {
        "questions": [{
            "stem": f"What is raster concept number {index}?",
            "options": [
                {"text": f"Option {option}", "misunderstanding": None if option == 1 else "A distractor."}
                for option in range(4)
            ],
            "correct_index": 1,
            "explanation": "Option 1 is correct because it matches the definition.",
            "difficulty": "easy",
        } for index in range(5)]
    }
    saved = client.put(
        f"/api/notes/{note_id}/topics/{topic_id}/content",
        json={
            "expected_version": 0,
            "content": {
                "notes": {"title": "Raster Graphics", "sections": [], "key_points": []},
                "questions": quiz,
            },
        },
    )
    assert saved.status_code == 200, saved.text

    response = client.get(f"/api/notes/{note_id}/topics/{topic_id}/quiz")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["questions"]) == 5
    assert body["questions"][0]["options"] == [
        "Option 0", "Option 1", "Option 2", "Option 3"
    ]
    assert "correct_index" not in response.text
    assert "explanation" not in response.text
    assert "misunderstanding" not in response.text

    authenticate(USER_B)
    assert client.get(f"/api/notes/{note_id}/topics/{topic_id}/quiz").status_code == 404


def test_private_topic_quiz_rejects_non_current_topic(client, monkeypatch, parsed_plan):
    authenticate(USER_A)
    note_id = create_note(client)
    created = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "Unit 1: Raster Graphics"},
    )
    topic_id = created.json()["units"][0]["topics"][0]["topic_id"]

    from app.routes import note_hierarchy

    async def replacement_plan(*_args, **_kwargs):
        return NoteSyllabusPlan(units=[
            NoteUnitPlan(title="New Unit", topics=[NoteTopicPlan(title="Only New Topic")])
        ])

    monkeypatch.setattr(note_hierarchy, "call_structured", replacement_plan)
    updated = client.post(
        f"/api/notes/{note_id}/syllabus",
        json={"text": "A completely replaced syllabus."},
    )
    assert updated.status_code == 201, updated.text

    response = client.get(f"/api/notes/{note_id}/topics/{topic_id}/quiz")
    assert response.status_code == 409



def test_note_content_and_reading_progress_reject_oversized_or_boolean_values():
    from pydantic import ValidationError

    from app.schemas.note_hierarchy import NoteContentUpdate, NoteReadingProgressUpdate

    with pytest.raises(ValidationError):
        NoteContentUpdate(content={"body": "x" * 100_000}, expected_version=0)
    with pytest.raises(ValidationError):
        NoteContentUpdate(content={}, expected_version=True)
    with pytest.raises(ValidationError):
        NoteContentUpdate(content={}, expected_version=0, change_source="dost")
    assert NoteContentUpdate(
        content={}, expected_version=0, change_source="dost",
        change_summary="Clarified the explanation at the student's request",
    ).change_source == "dost"
    with pytest.raises(ValidationError):
        NoteReadingProgressUpdate(percentage=True)
    assert NoteReadingProgressUpdate(percentage=100, status="completed").percentage == 100


def test_syllabus_parsing_uses_agent_ecosystem_when_feature_is_enabled(
    client, monkeypatch, settings_override
):
    from pydantic import SecretStr
    from app.routes import note_hierarchy

    settings_override(
        agent_ecosystem_enabled=True,
        agent_ecosystem_url="https://agents.example.test",
        agent_ecosystem_service_token=SecretStr("s" * 40),
    )
    seen = {}

    class FakeAgentClient:
        def __init__(self, **kwargs):
            seen["client_config"] = kwargs

        async def run_task(self, *, goal, input, access_token):
            seen["goal"] = goal
            seen["input"] = input
            seen["access_token"] = access_token
            return {
                "content": {
                    "units": [{
                        "title": "Unit 1: Basics",
                        "topics": [{"title": "Introduction", "subtopics": []}],
                    }]
                },
                "synthesis_metadata": {"verified": True},
            }

    async def unexpected_direct_llm(*_args, **_kwargs):
        raise AssertionError("Direct backend LLM must not run when Agent Ecosystem is enabled")

    monkeypatch.setattr(note_hierarchy, "AgentEcosystemClient", FakeAgentClient)
    monkeypatch.setattr(note_hierarchy, "call_structured", unexpected_direct_llm)
    authenticate(USER_A)
    note_id = create_note(client, "Mathematics")

    response = client.post(
        f"/api/notes/{note_id}/syllabus",
        headers={"Authorization": "Bearer validated-user-session"},
        json={"text": "Unit 1: Basics\n- Introduction"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["units"][0]["topics"][0]["title"] == "Introduction"
    assert seen["access_token"] == "validated-user-session"
    assert seen["input"]["syllabus_text"] == "Unit 1: Basics\n- Introduction"
    assert "validated-user-session" not in repr(seen["input"])
    assert "output_contract" in seen["input"]
