import httpx
import pytest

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
                content=b"x" * (64 * 1024 + 1),
            )
            assert oversized.status_code == 413
