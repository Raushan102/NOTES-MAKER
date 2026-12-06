import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException

from agent_ecosystem.integrations.notes_maker_api import NotesMakerAPIClient, NotesMakerAPIConfig
from agent_ecosystem.integrations.notes_maker_bridge import NotesMakerGenerationBridge

from agent_ecosystem.service_app import ServiceSettings, create_app


class FakeProgressAPI:
    def __init__(self):
        self.progress = []

    async def report_generation_progress(self, note_id, job_id, **kwargs):
        self.progress.append((note_id, job_id, kwargs))


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.api = FakeProgressAPI()

    async def generate_topic(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "task_id": "task-123",
            "note_id": kwargs["note_id"],
            "topic_id": kwargs["topic_id"],
            "saved": {"version": 2},
        }


def settings():
    return ServiceSettings(
        model_config_path=__import__("pathlib").Path("unused-models.toml"),
        notes_maker_api_base_url="https://notes.example.test",
        service_token="s" * 40,
        checkpoint_db_path=__import__("pathlib").Path("unused-checkpoints.sqlite3"),
    )


@pytest.mark.asyncio
async def test_private_service_requires_service_and_user_tokens():
    bridge = FakeBridge()
    app = create_app(settings(), bridge_override=bridge)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200

            missing_service = await client.post(
                "/v1/notes/1/topics/2/generate",
                headers={"Authorization": "Bearer user-jwt"},
                json={"job_id": 1, "expected_content_version": 0},
            )
            assert missing_service.status_code == 401

            missing_user = await client.post(
                "/v1/notes/1/topics/2/generate",
                headers={"X-Agent-Service-Token": "s" * 40},
                json={"job_id": 1, "expected_content_version": 0},
            )
            assert missing_user.status_code == 401

            response = await client.post(
                "/v1/notes/4/topics/9/generate",
                headers={
                    "Authorization": "Bearer user-jwt",
                    "X-Agent-Service-Token": "s" * 40,
                },
                json={
                    "additional_instructions": "Use simple examples",
                    "job_id": 88,
                    "expected_content_version": 2,
                },
            )

    assert response.status_code == 200
    assert callable(bridge.calls[0]["on_progress"])
    await bridge.calls[0]["on_progress"]("Executing planned work packages", 35)
    assert bridge.api.progress == [(
        4, 88, {"stage": "Executing planned work packages", "progress": 35,
                "service_token": "s" * 40}
    )]
    assert bridge.calls == [{
        "note_id": 4,
        "topic_id": 9,
        "access_token": "user-jwt",
        "additional_instructions": "Use simple examples",
        "expected_content_version": 2,
        "on_progress": bridge.calls[0]["on_progress"],
    }]


@pytest.mark.asyncio
async def test_private_service_rejects_wrong_service_token():
    app = create_app(settings(), bridge_override=FakeBridge())
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/v1/notes/1/topics/2/generate",
                headers={
                    "Authorization": "Bearer user-jwt",
                    "X-Agent-Service-Token": "wrong",
                },
                json={"job_id": 1, "expected_content_version": 0},
            )
    assert response.status_code == 401


def test_service_settings_enforce_long_service_secret_and_positive_limits():
    with pytest.raises(ValueError, match="at least 32"):
        ServiceSettings(
            model_config_path=__import__("pathlib").Path("models.toml"),
            notes_maker_api_base_url="https://notes.example.test",
            service_token="short",
            checkpoint_db_path=__import__("pathlib").Path("runtime.sqlite3"),
        )



@pytest.mark.asyncio
async def test_private_service_rejects_unknown_fields_and_oversized_request_bodies():
    app = create_app(settings(), bridge_override=FakeBridge())
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {
                "Authorization": "Bearer user-jwt",
                "X-Agent-Service-Token": "s" * 40,
            }
            extra = await client.post(
                "/v1/notes/1/topics/2/generate",
                headers=headers,
                json={"job_id": 1, "expected_content_version": 0, "unexpected": "field"},
            )
            assert extra.status_code == 422

            oversized = await client.post(
                "/v1/notes/1/topics/2/generate",
                headers={**headers, "Content-Type": "application/json"},
                content=b"x" * (256 * 1024 + 1),
            )
            assert oversized.status_code == 413



@pytest.mark.asyncio
async def test_authenticated_end_to_end_generation_saves_and_streams_progress():
    backend = FastAPI()
    saved = {}
    progress = []

    @backend.get("/api/notes/4")
    async def get_note(authorization: str | None = Header(default=None)):
        if authorization != "Bearer user-session-token":
            raise HTTPException(status_code=401)
        return {
            "id": 4,
            "title": "Management Information Systems",
            "note_data": {"metadata": {"subject": "ERP", "language": "English"}},
        }

    @backend.get("/api/notes/4/structure")
    async def get_structure(authorization: str | None = Header(default=None)):
        if authorization != "Bearer user-session-token":
            raise HTTPException(status_code=401)
        return {
            "note_id": 4,
            "title": "Management Information Systems",
            "metadata": {"subject": "ERP", "language": "English"},
            "instructions": {"learner_level": "beginner"},
            "units": [{"title": "Unit 1", "topics": [{"id": 9, "title": "ERP evolution"}]}],
        }

    @backend.get("/api/notes/4/topics/9")
    async def get_topic(authorization: str | None = Header(default=None)):
        if authorization != "Bearer user-session-token":
            raise HTTPException(status_code=401)
        return {
            "note_id": 4,
            "topic_id": 9,
            "title": "ERP evolution",
            "content": {},
            "instructions": {"learner_level": "beginner"},
            "generation": {"content_version": 2},
        }

    @backend.put("/api/notes/4/topics/9/content")
    async def save_content(payload: dict, authorization: str | None = Header(default=None)):
        if authorization != "Bearer user-session-token":
            raise HTTPException(status_code=401)
        if payload["expected_version"] != 2:
            raise HTTPException(status_code=409)
        saved["content"] = payload["content"]
        saved["change_summary"] = payload["change_summary"]
        return {"topic_id": 9, "version": 3}

    @backend.post("/api/notes/4/generation-jobs/88/agent-progress")
    async def receive_progress(
        payload: dict,
        x_agent_service_token: str | None = Header(default=None),
    ):
        if x_agent_service_token != "s" * 40:
            raise HTTPException(status_code=401)
        progress.append(payload)
        return {}

    api = NotesMakerAPIClient(
        NotesMakerAPIConfig("http://127.0.0.1:8000"),
        transport=httpx.ASGITransport(app=backend),
    )
    task_inputs = []

    def generated_content():
        return {
            "notes": {
                "title": "ERP evolution",
                "sections": [
                    {"heading": "Definition", "body": "ERP integrates business processes."},
                    {"heading": "History", "body": "ERP systems evolved from material planning."},
                    {"heading": "Benefits", "body": "ERP improves information sharing."},
                ],
                "key_points": ["Integrated processes", "Shared information", "Centralized records"],
            },
            "questions": {
                "questions": [
                    {
                        "stem": f"Question {index}: What does ERP integrate?",
                        "options": [
                            {"text": "Business processes"},
                            {"text": "Only printers"},
                            {"text": "Weather reports"},
                            {"text": "Audio tracks"},
                        ],
                        "correct_index": 0,
                        "explanation": "ERP integrates core business processes.",
                        "difficulty": "easy",
                    }
                    for index in range(1, 6)
                ]
            },
            "quality_check": {"notes_ok": True, "questions_ok": True, "issues": []},
        }

    async def task_runner(task, *, on_progress=None):
        task_inputs.append(task.input)
        assert "user-session-token" not in repr(task.input)
        await on_progress("Executing planned work packages", 35)
        await on_progress("Independent quality verification", 88)
        return {"content": generated_content()}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    service = create_app(settings(), bridge_override=bridge)
    transport = httpx.ASGITransport(app=service)
    async with service.router.lifespan_context(service):
        async with httpx.AsyncClient(transport=transport, base_url="http://service") as client:
            response = await client.post(
                "/v1/notes/4/topics/9/generate",
                headers={
                    "Authorization": "Bearer user-session-token",
                    "X-Agent-Service-Token": "s" * 40,
                },
                json={"job_id": 88, "expected_content_version": 2},
            )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["saved"] == {"topic_id": 9, "version": 3}
    assert saved["content"]["notes"]["title"] == "ERP evolution"
    assert saved["change_summary"] == "Generated by the agent ecosystem"
    assert [item["progress"] for item in progress] == [8, 18, 35, 88, 94, 97]
    assert len(task_inputs) == 1


def test_service_settings_require_research_gateway_url_and_token_together():
    from pathlib import Path

    with pytest.raises(ValueError, match="configured together"):
        ServiceSettings(
            model_config_path=Path("models.toml"),
            notes_maker_api_base_url="https://notes.example.test",
            service_token="s" * 40,
            checkpoint_db_path=Path("runtime.sqlite3"),
            research_gateway_url="https://research.internal",
        )
    with pytest.raises(ValueError, match="at least 32"):
        ServiceSettings(
            model_config_path=Path("models.toml"),
            notes_maker_api_base_url="https://notes.example.test",
            service_token="s" * 40,
            checkpoint_db_path=Path("runtime.sqlite3"),
            research_gateway_url="https://research.internal",
            research_gateway_token="short",
        )


class GenericTaskBridge:
    def __init__(self):
        self.tasks = []

        async def run(task):
            self.tasks.append(task)
            return {
                "content": {"units": [{"title": "Unit 1", "topics": []}]},
                "synthesis_metadata": {"verified": True},
            }

        self.task_runner = run


@pytest.mark.asyncio
async def test_generic_task_endpoint_requires_both_credentials_and_grants_no_tools():
    bridge = GenericTaskBridge()
    app = create_app(settings(), bridge_override=bridge)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://service") as client:
            missing_service = await client.post(
                "/v1/tasks/run",
                headers={"Authorization": "Bearer short-lived-user-jwt"},
                json={"goal": "Parse syllabus", "input": {"text": "Unit 1"}},
            )
            assert missing_service.status_code == 401

            missing_user = await client.post(
                "/v1/tasks/run",
                headers={"X-Agent-Service-Token": "s" * 40},
                json={"goal": "Parse syllabus", "input": {"text": "Unit 1"}},
            )
            assert missing_user.status_code == 401

            response = await client.post(
                "/v1/tasks/run",
                headers={
                    "Authorization": "Bearer short-lived-user-jwt",
                    "X-Agent-Service-Token": "s" * 40,
                },
                json={
                    "goal": "Parse a syllabus and return the requested JSON contract",
                    "input": {"text": "Unit 1", "output_contract": {"type": "object"}},
                },
            )

    assert response.status_code == 200, response.text
    assert response.json()["content"]["units"][0]["title"] == "Unit 1"
    assert response.json()["synthesis_metadata"]["verified"] is True
    assert len(bridge.tasks) == 1
    task = bridge.tasks[0]
    assert task.allowed_tools == frozenset()
    assert task.retry_safe is False
    assert "short-lived-user-jwt" not in repr(task.input)
