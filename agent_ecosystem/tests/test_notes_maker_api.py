import json

import httpx
import pytest

from agent_ecosystem.integrations.notes_maker_api import (
    NotesMakerAPIClient,
    NotesMakerAPIConfig,
    NotesMakerAPIError,
)


@pytest.mark.asyncio
async def test_api_client_uses_user_bearer_and_saves_with_version_guard():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"topic_id": 7, "version": 3})

    client = NotesMakerAPIClient(
        NotesMakerAPIConfig("http://127.0.0.1:8000"),
        transport=httpx.MockTransport(handler),
    )
    result = await client.save_topic_content(
        4, 7, expected_version=2, content={"sections": []},
        access_token="short-lived-user-token",
    )

    assert result == {"topic_id": 7, "version": 3}
    assert seen["method"] == "PUT"
    assert seen["url"] == "http://127.0.0.1:8000/api/notes/4/topics/7/content"
    assert seen["authorization"] == "Bearer short-lived-user-token"
    assert seen["payload"]["expected_version"] == 2
    assert seen["payload"]["change_source"] == "assistant"


@pytest.mark.asyncio
async def test_api_client_reads_owned_note_and_structure():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/topics/8"):
            return httpx.Response(200, json={
                "note_id": 5, "topic_id": 8, "title": "DDA",
                "generation": {"content_version": 2},
            })
        return httpx.Response(200, json={
            "note_id": 5, "title": "Computer Graphics",
            "metadata": {"subject": "Computer Graphics"},
            "instructions": {"language": "en"},
            "units": [],
        })

    client = NotesMakerAPIClient(
        NotesMakerAPIConfig("https://notes.example.test"),
        transport=httpx.MockTransport(handler),
    )
    note = await client.get_note(5, access_token="user-token")
    await client.get_structure(5, access_token="user-token")
    await client.get_topic(5, 8, access_token="user-token")

    assert note["id"] == 5
    assert note["title"] == "Computer Graphics"
    assert note["note_data"]["metadata"]["subject"] == "Computer Graphics"
    assert paths == [
        "/api/notes/5/structure",
        "/api/notes/5/structure",
        "/api/notes/5/topics/8",
    ]


@pytest.mark.asyncio
async def test_api_client_does_not_follow_redirects_or_hide_conflicts():
    def redirect(_request):
        return httpx.Response(307, headers={"Location": "https://evil.example/"})

    client = NotesMakerAPIClient(
        NotesMakerAPIConfig("https://notes.example.test"),
        transport=httpx.MockTransport(redirect),
    )
    with pytest.raises(NotesMakerAPIError, match="redirects are not followed"):
        await client.get_note(1, access_token="user-token")

    def conflict(_request):
        return httpx.Response(409, json={"detail": "version conflict"})

    client = NotesMakerAPIClient(
        NotesMakerAPIConfig("https://notes.example.test"),
        transport=httpx.MockTransport(conflict),
    )
    with pytest.raises(NotesMakerAPIError) as error:
        await client.get_note(1, access_token="user-token")
    assert error.value.status_code == 409


def test_api_config_requires_https_except_loopback_and_valid_ids():
    with pytest.raises(ValueError, match="must use HTTPS"):
        NotesMakerAPIConfig("http://notes.example.test")
    with pytest.raises(ValueError, match="absolute"):
        NotesMakerAPIConfig("/api")
    with pytest.raises(ValueError, match="positive integer"):
        NotesMakerAPIClient._validate_id(True, "note_id")


@pytest.mark.asyncio
async def test_api_client_enforces_application_content_size_and_strict_version():
    client = NotesMakerAPIClient(NotesMakerAPIConfig("https://notes.example.test"))
    with pytest.raises(ValueError, match="100,000 characters"):
        await client.save_topic_content(
            1, 2, expected_version=0, content={"body": "x" * 100_001},
            access_token="token",
        )
    with pytest.raises(ValueError, match="non-negative integer"):
        await client.save_topic_content(
            1, 2, expected_version=True, content={},
            access_token="token",
        )



@pytest.mark.asyncio
async def test_api_client_reports_progress_with_service_secret_without_user_bearer():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["service_token"] = request.headers.get("X-Agent-Service-Token")
        seen["authorization"] = request.headers.get("Authorization")
        seen["payload"] = json.loads(request.content)
        return httpx.Response(204)

    client = NotesMakerAPIClient(
        NotesMakerAPIConfig("https://notes.example.test"),
        transport=httpx.MockTransport(handler),
    )
    await client.report_generation_progress(
        4, 88, stage="Executing planned work packages", progress=35,
        service_token="s" * 40,
    )

    assert seen == {
        "path": "/api/notes/4/generation-jobs/88/agent-progress",
        "service_token": "s" * 40,
        "authorization": None,
        "payload": {"stage": "Executing planned work packages", "progress": 35},
    }
