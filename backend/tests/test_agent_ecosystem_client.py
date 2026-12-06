from __future__ import annotations

import asyncio

import httpx
import pytest

from app.services.agent_ecosystem_client import AgentEcosystemClient, AgentEcosystemError


def test_agent_ecosystem_client_forwards_user_and_service_credentials_only_to_private_endpoint():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        seen["service_token"] = request.headers.get("x-agent-service-token")
        seen["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json={
            "task_id": "task-1",
            "note_id": 12,
            "topic_id": 34,
            "saved": {"version": 3},
        })

    client = AgentEcosystemClient(
        base_url="https://agents.example.test",
        service_token="s" * 40,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(client.generate_topic(
        job_id=56, note_id=12, topic_id=34, expected_content_version=2,
        access_token="user-jwt-never-persist"
    ))

    assert result["saved"]["version"] == 3
    assert seen == {
        "url": "https://agents.example.test/v1/notes/12/topics/34/generate",
        "authorization": "Bearer user-jwt-never-persist",
        "service_token": "s" * 40,
        "body": '{"job_id":56,"expected_content_version":2}',
    }


def test_agent_ecosystem_client_rejects_insecure_remote_url_and_short_secret():
    with pytest.raises(ValueError, match="HTTPS"):
        AgentEcosystemClient(
            base_url="http://agents.example.test",
            service_token="s" * 40,
        )
    with pytest.raises(ValueError, match="32 characters"):
        AgentEcosystemClient(
            base_url="https://agents.example.test",
            service_token="short",
        )


def test_agent_ecosystem_client_rejects_redirects_without_following_them():
    client = AgentEcosystemClient(
        base_url="https://agents.example.test",
        service_token="s" * 40,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(307, headers={"location": "https://attacker.test/"})
        ),
    )
    with pytest.raises(AgentEcosystemError, match="redirect"):
        asyncio.run(client.generate_topic(
            job_id=3, note_id=1, topic_id=2, expected_content_version=0, access_token="user-jwt"
        ))


def test_agent_ecosystem_client_rejects_incomplete_save_receipts():
    client = AgentEcosystemClient(
        base_url="https://agents.example.test",
        service_token="s" * 40,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={
                "task_id": "task-1", "note_id": 1, "topic_id": 2, "saved": {}
            })
        ),
    )
    with pytest.raises(AgentEcosystemError, match="incomplete save receipt"):
        asyncio.run(client.generate_topic(
            job_id=3, note_id=1, topic_id=2, expected_content_version=0, access_token="user-jwt"
        ))


def test_agent_ecosystem_client_runs_generic_tasks_with_both_private_credentials():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        seen["service_token"] = request.headers.get("x-agent-service-token")
        seen["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json={
            "content": {"reply": "A fraction represents equal parts of a whole."},
            "synthesis_metadata": {"verified": True},
        })

    client = AgentEcosystemClient(
        base_url="https://agents.example.test",
        service_token="s" * 40,
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(client.run_task(
        goal="Answer the student's question and return a JSON reply.",
        input={"question": "What is a fraction?", "output_contract": {"type": "object"}},
        access_token="short-lived-user-jwt",
    ))

    assert result["content"]["reply"].startswith("A fraction")
    assert result["synthesis_metadata"]["verified"] is True
    assert seen["url"] == "https://agents.example.test/v1/tasks/run"
    assert seen["authorization"] == "Bearer short-lived-user-jwt"
    assert seen["service_token"] == "s" * 40
    assert '"short-lived-user-jwt"' not in seen["body"]


def test_agent_ecosystem_client_rejects_oversized_or_non_json_task_inputs():
    client = AgentEcosystemClient(
        base_url="https://agents.example.test",
        service_token="s" * 40,
        transport=httpx.MockTransport(lambda _request: httpx.Response(500)),
    )
    with pytest.raises(ValueError, match="200 KB request limit"):
        asyncio.run(client.run_task(
            goal="Run a task",
            input={"text": "x" * 210_000},
            access_token="user-jwt",
        ))
    with pytest.raises(ValueError, match="valid JSON"):
        asyncio.run(client.run_task(
            goal="Run a task",
            input={"value": object()},
            access_token="user-jwt",
        ))
