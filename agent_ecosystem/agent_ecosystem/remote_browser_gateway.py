"""Authenticated remote bridge to a separately deployed research gateway.

The browser worker calls this client; it never receives unrestricted HTTP access.
The gateway process owns BrowserNetworkGateway and its trusted acquisition stack.
"""
from __future__ import annotations

import base64
import hmac
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .acquisition import FetchedDocument
from .browser_rendering import BrowserNetworkGateway
from .request_limits import RequestBodyLimitMiddleware


class BrowserFetchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=4096)
    method: str = Field(default="GET", pattern="^(GET|HEAD)$")
    redirect_depth: int = Field(default=0, ge=0, le=10)


class BrowserFetchResponse(BaseModel):
    url: str
    status_code: int
    content_type: str
    body_base64: str
    redirect_location: str | None = None
    resolved_ips: list[str]
    connected_ip: str
    headers: dict[str, str]


def create_browser_gateway_app(
    gateway: BrowserNetworkGateway, *, service_token: str
) -> FastAPI:
    """Create a private gateway API around an already policy-configured gateway."""
    if len(service_token) < 32:
        raise ValueError("Browser gateway service token must contain at least 32 characters")
    app = FastAPI(
        title="Private Browser Network Gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=8 * 1024)

    @app.post("/internal/browser-fetch", response_model=BrowserFetchResponse)
    async def fetch_resource(
        payload: BrowserFetchRequest,
        x_browser_gateway_token: str | None = Header(default=None),
    ):
        if not x_browser_gateway_token or not hmac.compare_digest(
            x_browser_gateway_token.encode(), service_token.encode()
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            result = await gateway.fetch(
                payload.url,
                method=payload.method,
                redirect_depth=payload.redirect_depth,
            )
        except Exception as exc:
            # Do not leak DNS, policy, or internal transport details to the worker.
            raise HTTPException(status_code=403, detail="Resource blocked by gateway policy") from exc
        return BrowserFetchResponse(
            url=result.url,
            status_code=result.status_code,
            content_type=result.content_type,
            body_base64=base64.b64encode(result.body).decode("ascii"),
            redirect_location=result.redirect_location,
            resolved_ips=list(result.resolved_ips),
            connected_ip=result.connected_ip or "",
            headers={
                key: value for key, value in result.headers.items()
                if key.lower() in {
                    "content-type", "content-language", "last-modified",
                    "cache-control", "etag", "location",
                }
            },
        )

    return app


class RemoteBrowserNetworkGateway:
    """Browser worker client for the private, policy-enforcing gateway API."""

    def __init__(
        self,
        base_url: str,
        *,
        service_token: str,
        timeout_seconds: float = 35.0,
        max_response_bytes: int = 4_300_000,
        client: Any = None,
    ) -> None:
        parsed = urlsplit(base_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {
            "localhost", "127.0.0.1", "::1"
        }
        if parsed.scheme != "https" and not local_http:
            raise ValueError("Browser gateway URL must use HTTPS (except loopback development)")
        if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Browser gateway URL must be a plain origin/path")
        if len(service_token) < 32:
            raise ValueError("Browser gateway service token must contain at least 32 characters")
        if timeout_seconds <= 0 or max_response_bytes < 1:
            raise ValueError("Browser gateway timeout and response limit must be positive")
        self.base_url = base_url.rstrip("/") + "/internal/browser-fetch"
        self.service_token = service_token
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self._client = client
        self._owns_client = client is None
        self._requests = 0
        self._bytes = 0

    @property
    def usage(self) -> tuple[int, int]:
        return self._requests, self._bytes

    async def fetch(
        self, url: str, *, method: str = "GET", redirect_depth: int = 0
    ) -> FetchedDocument:
        if method not in {"GET", "HEAD"}:
            raise ValueError("Only GET and HEAD are supported")
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            )
        response = await self._client.post(
            self.base_url,
            headers={"X-Browser-Gateway-Token": self.service_token},
            json={"url": url, "method": method, "redirect_depth": redirect_depth},
        )
        self._requests += 1
        response.raise_for_status()
        if len(response.content) > self.max_response_bytes:
            raise ValueError("Browser gateway response exceeds worker limit")
        data = response.json()
        body = base64.b64decode(data["body_base64"], validate=True)
        if len(body) > 3_200_000:
            raise ValueError("Decoded browser resource exceeds worker limit")
        self._bytes += len(body)
        return FetchedDocument(
            url=data["url"],
            status_code=data["status_code"],
            content_type=data["content_type"],
            body=body,
            redirect_location=data.get("redirect_location"),
            resolved_ips=tuple(data["resolved_ips"]),
            connected_ip=data["connected_ip"],
            headers=data.get("headers", {}),
        )

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
