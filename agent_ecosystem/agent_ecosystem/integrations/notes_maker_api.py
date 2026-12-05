"""Authenticated API-only client for the NOTES-MAKER application.

The caller supplies a short-lived bearer token for each operation. This client
never reads the application database and never stores credentials in task state.
"""
from __future__ import annotations

import ipaddress
import json as json_module
from dataclasses import dataclass
from urllib.parse import urlsplit



class NotesMakerAPIError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class NotesMakerAPIConfig:
    base_url: str
    timeout_seconds: float = 30.0
    max_response_bytes: int = 2_000_000

    def __post_init__(self) -> None:
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("NOTES-MAKER base URL must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("NOTES-MAKER base URL cannot contain credentials, query, or fragment")
        if parsed.path not in {"", "/"}:
            raise ValueError("NOTES-MAKER base URL must be the API origin without a path prefix")
        if parsed.scheme != "https":
            try:
                address = ipaddress.ip_address(parsed.hostname)
                loopback = address.is_loopback
            except ValueError:
                loopback = parsed.hostname.lower() in {"localhost", "localhost.localdomain"}
            if not loopback:
                raise ValueError("Non-local NOTES-MAKER API URLs must use HTTPS")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")


class NotesMakerAPIClient:
    """Calls authenticated NOTES-MAKER endpoints using the caller's user token."""

    def __init__(self, config: NotesMakerAPIConfig, *, transport=None) -> None:
        self.config = config
        self._transport = transport

    async def _request(
        self, method: str, path: str, *, access_token: str | None = None,
        json=None, extra_headers: dict[str, str] | None = None,
    ):
        if access_token is None and not extra_headers:
            raise ValueError("An authenticated credential is required")
        if access_token is not None and not access_token.strip():
            raise ValueError("A user access token is required")
        try:
            import httpx
        except ImportError as exc:
            raise NotesMakerAPIError(
                "Install the optional 'notes-api' dependency to use this adapter"
            ) from exc

        headers = {"Accept": "application/json"}
        if access_token is not None:
            headers["Authorization"] = f"Bearer {access_token}"
        if extra_headers:
            headers.update(extra_headers)
        body = None
        if json is not None:
            body = json_module.dumps(json, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(body) > self.config.max_response_bytes:
                raise ValueError("NOTES-MAKER API request exceeds the configured byte limit")
            headers["Content-Type"] = "application/json"
        url = self.config.base_url.rstrip("/") + "/api" + path
        timeout = httpx.Timeout(self.config.timeout_seconds)
        limits = httpx.Limits(max_connections=5, max_keepalive_connections=2)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                async with client.stream(method, url, headers=headers, content=body) as response:
                    if response.is_redirect:
                        raise NotesMakerAPIError("NOTES-MAKER API redirects are not followed")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > self.config.max_response_bytes:
                            raise NotesMakerAPIError("NOTES-MAKER API response exceeded its size limit")
                        body.extend(chunk)
                    if response.status_code < 200 or response.status_code >= 300:
                        raise NotesMakerAPIError(
                            f"NOTES-MAKER API returned HTTP {response.status_code}",
                            status_code=response.status_code,
                        )
                    if response.status_code == 204:
                        return None
                    try:
                        return json_module.loads(body)
                    except (ValueError, TypeError) as exc:
                        raise NotesMakerAPIError("NOTES-MAKER API returned invalid JSON") from exc
        except NotesMakerAPIError:
            raise
        except Exception as exc:
            # Do not include exception text: HTTP libraries may include request
            # URLs or other details that should not enter model-visible diagnostics.
            raise NotesMakerAPIError("NOTES-MAKER API request failed") from exc

    async def get_note(self, note_id: int, *, access_token: str) -> dict:
        """Return normalized note metadata from the existing owned-structure API.

        NOTES-MAKER intentionally exposes note metadata through
        GET /notes/{id}/structure; there is no standalone GET /notes/{id}
        endpoint. Keep the bridge's normalized note shape at this boundary.
        """
        self._validate_id(note_id, "note_id")
        structure = await self.get_structure(note_id, access_token=access_token)
        if not isinstance(structure, dict) or structure.get("note_id") != note_id:
            raise NotesMakerAPIError("NOTES-MAKER returned an invalid note structure")
        return {
            "id": note_id,
            "title": structure.get("title"),
            "note_data": {
                "metadata": structure.get("metadata", {}),
                "instructions": structure.get("instructions", {}),
            },
        }

    async def get_structure(self, note_id: int, *, access_token: str) -> dict:
        self._validate_id(note_id, "note_id")
        return await self._request("GET", f"/notes/{note_id}/structure", access_token=access_token)

    async def get_topic(self, note_id: int, topic_id: int, *, access_token: str) -> dict:
        self._validate_id(note_id, "note_id")
        self._validate_id(topic_id, "topic_id")
        return await self._request(
            "GET", f"/notes/{note_id}/topics/{topic_id}", access_token=access_token
        )

    async def save_topic_content(
        self,
        note_id: int,
        topic_id: int,
        *,
        expected_version: int,
        content: dict,
        access_token: str,
        change_summary: str = "Generated by the agent ecosystem",
    ) -> dict:
        self._validate_id(note_id, "note_id")
        self._validate_id(topic_id, "topic_id")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")
        if not isinstance(content, dict):
            raise TypeError("content must be a JSON object")
        try:
            encoded_content = json_module.dumps(
                content, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("content must contain valid JSON values") from exc
        if len(encoded_content) > 100_000:
            raise ValueError("NOTES-MAKER topic content cannot exceed 100,000 characters")
        if not change_summary.strip() or len(change_summary) > 500:
            raise ValueError("change_summary must contain 1 to 500 characters")
        payload = {
            "expected_version": expected_version,
            "content": content,
            "change_source": "assistant",
            "change_summary": change_summary,
        }
        return await self._request(
            "PUT",
            f"/notes/{note_id}/topics/{topic_id}/content",
            access_token=access_token,
            json=payload,
        )

    async def report_generation_progress(
        self, note_id: int, job_id: int, *, stage: str, progress: int,
        service_token: str,
    ) -> None:
        """Send runtime progress to the owning persisted NOTES-MAKER job."""
        self._validate_id(note_id, "note_id")
        self._validate_id(job_id, "job_id")
        if not isinstance(stage, str) or not stage.strip() or len(stage) > 160:
            raise ValueError("stage must contain 1 to 160 characters")
        if isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 98:
            raise ValueError("progress must be an integer from 0 to 98")
        if len(service_token) < 32:
            raise ValueError("service_token must contain at least 32 characters")
        await self._request(
            "POST",
            f"/notes/{note_id}/generation-jobs/{job_id}/agent-progress",
            json={"stage": stage, "progress": progress},
            extra_headers={"X-Agent-Service-Token": service_token},
        )

    @staticmethod
    def _validate_id(value: int, field: str) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{field} must be a positive integer")
