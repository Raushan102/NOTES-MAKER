"""Authenticated client for the private model-independent agent ecosystem service.

The user's bearer token is passed only for the duration of one generation
request. It is never persisted in a job row, checkpoint, or log.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any
from urllib.parse import urlsplit

import httpx


class AgentEcosystemError(RuntimeError):
    """Safe, non-secret-bearing error returned by the private agent service."""


@dataclass(frozen=True)
class AgentEcosystemClient:
    base_url: str
    service_token: str
    timeout_seconds: float = 300.0
    transport: Any = None

    def __post_init__(self) -> None:
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("Agent ecosystem URL must be an API origin")
        if parsed.scheme != "https" and parsed.hostname.lower() not in {
            "localhost", "localhost.localdomain", "127.0.0.1", "::1"
        }:
            raise ValueError("Non-local agent ecosystem URLs must use HTTPS")
        if len(self.service_token) < 32:
            raise ValueError("Agent ecosystem service token must contain at least 32 characters")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

    async def generate_topic(
        self, *, job_id: int, note_id: int, topic_id: int,
        expected_content_version: int, access_token: str
    ) -> dict[str, Any]:
        if isinstance(job_id, bool) or not isinstance(job_id, int) or job_id < 1:
            raise ValueError("job_id must be a positive integer")
        if isinstance(note_id, bool) or not isinstance(note_id, int) or note_id < 1:
            raise ValueError("note_id must be a positive integer")
        if isinstance(topic_id, bool) or not isinstance(topic_id, int) or topic_id < 1:
            raise ValueError("topic_id must be a positive integer")
        if (
            isinstance(expected_content_version, bool)
            or not isinstance(expected_content_version, int)
            or expected_content_version < 0
        ):
            raise ValueError("expected_content_version must be a non-negative integer")
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("A current user access token is required")

        url = (
            f"{self.base_url.rstrip('/')}/v1/notes/{note_id}/topics/"
            f"{topic_id}/generate"
        )
        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-Agent-Service-Token": self.service_token,
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json={
                        "job_id": job_id,
                        "expected_content_version": expected_content_version,
                    },
                )
        except httpx.HTTPError as exc:
            raise AgentEcosystemError("The private agent ecosystem service could not be reached") from exc

        if response.is_redirect:
            raise AgentEcosystemError("The private agent ecosystem service returned a redirect")
        if response.status_code < 200 or response.status_code >= 300:
            # Do not relay response bodies: they may contain provider or user data.
            raise AgentEcosystemError(
                f"The private agent ecosystem service returned HTTP {response.status_code}"
            )
        try:
            result = response.json()
        except ValueError as exc:
            raise AgentEcosystemError("The private agent ecosystem service returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise AgentEcosystemError("The private agent ecosystem service returned an invalid result")
        saved = result.get("saved")
        if (
            result.get("note_id") != note_id
            or result.get("topic_id") != topic_id
            or not isinstance(saved, dict)
            or isinstance(saved.get("version"), bool)
            or not isinstance(saved.get("version"), int)
            or saved["version"] < 1
        ):
            raise AgentEcosystemError("The private agent ecosystem service returned an incomplete save receipt")
        return result


    async def run_task(
        self, *, goal: str, input: dict[str, Any], access_token: str
    ) -> dict[str, Any]:
        """Run a bounded ecosystem task without granting tools or persisting user credentials."""
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 12_000:
            raise ValueError("goal must contain 1 to 12000 characters")
        if not isinstance(input, dict):
            raise TypeError("input must be a JSON object")
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("A current user access token is required")
        try:
            encoded = json.dumps(input, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Task input must contain valid JSON values") from exc
        if len(encoded.encode("utf-8")) > 200_000:
            raise ValueError("Agent task input exceeds the configured 200 KB request limit")

        headers = {
            "Authorization": f"Bearer {access_token}",
            "X-Agent-Service-Token": self.service_token,
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                response = await client.post(
                    f"{self.base_url.rstrip('/')}/v1/tasks/run",
                    headers=headers,
                    json={"goal": goal, "input": input},
                )
        except httpx.HTTPError as exc:
            raise AgentEcosystemError("The private agent ecosystem service could not be reached") from exc

        if response.is_redirect:
            raise AgentEcosystemError("The private agent ecosystem service returned a redirect")
        if response.status_code < 200 or response.status_code >= 300:
            raise AgentEcosystemError(
                f"The private agent ecosystem service returned HTTP {response.status_code}"
            )
        if len(response.content) > 2_000_000:
            raise AgentEcosystemError("The private agent ecosystem service response exceeded its size limit")
        try:
            result = response.json()
        except ValueError as exc:
            raise AgentEcosystemError("The private agent ecosystem service returned invalid JSON") from exc
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("content"), dict)
            or not isinstance(result.get("synthesis_metadata", {}), dict)
        ):
            raise AgentEcosystemError("The private agent ecosystem service returned an incomplete task result")
        return result
