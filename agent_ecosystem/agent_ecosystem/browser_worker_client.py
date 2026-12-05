"""Trusted client for the isolated Chromium worker's private render API."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from .research import canonicalize_source_url


@dataclass(frozen=True)
class BrowserWorkerResult:
    text: str
    content_type: str
    metadata: dict[str, str]


class BrowserWorkerClient:
    """Calls only the separately deployed worker; never opens target-site sockets."""

    def __init__(
        self,
        base_url: str,
        *,
        worker_token: str,
        timeout_seconds: float = 40.0,
        max_response_bytes: int = 2_000_000,
        client: Any = None,
    ) -> None:
        parsed = urlsplit(base_url)
        loopback_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not loopback_http:
            raise ValueError("Browser worker URL must use HTTPS except for loopback development")
        if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Browser worker URL must be a plain origin/path")
        if len(worker_token) < 32:
            raise ValueError("Browser worker token must contain at least 32 characters")
        if timeout_seconds <= 0 or max_response_bytes < 1:
            raise ValueError("Browser worker timeout and response limit must be positive")
        self.endpoint = base_url.rstrip("/") + "/internal/render"
        self.worker_token = worker_token
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._client = client
        self._owns_client = client is None

    async def render(self, url: str) -> BrowserWorkerResult:
        safe_url = canonicalize_source_url(url)
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            )
        async with self._client.stream(
            "POST",
            self.endpoint,
            headers={"X-Browser-Worker-Token": self.worker_token},
            json={"url": safe_url},
        ) as response:
            response.raise_for_status()
            content_length = response.headers.get("content-length")
            if content_length and int(content_length) > self.max_response_bytes:
                raise ValueError("Browser worker response exceeds configured limit")
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > self.max_response_bytes:
                    raise ValueError("Browser worker response exceeds configured limit")
                chunks.append(chunk)
        data = json.loads(b"".join(chunks))
        if not isinstance(data, dict):
            raise ValueError("Browser worker returned an invalid response")
        text = data.get("text")
        content_type = data.get("content_type")
        metadata = data.get("metadata", {})
        if not isinstance(text, str) or len(text) > 1_500_000:
            raise ValueError("Browser worker returned invalid or oversized text")
        if not isinstance(content_type, str) or len(content_type) > 200:
            raise ValueError("Browser worker returned invalid content type")
        if (
            not isinstance(metadata, dict)
            or len(metadata) > 20
            or any(
                not isinstance(key, str) or len(key) > 100
                or not isinstance(value, str) or len(value) > 1000
                for key, value in metadata.items()
            )
        ):
            raise ValueError("Browser worker returned invalid or oversized metadata")
        return BrowserWorkerResult(text, content_type, metadata)

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
