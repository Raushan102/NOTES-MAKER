"""Minimal private HTTP API for the isolated Chromium worker.

This process receives render jobs and can contact only the authenticated research
gateway. It does not load model credentials, NOTES-MAKER JWTs, or application DBs.
"""
from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .browser_rendering import BrowserRenderLimits, PlaywrightBrowserRenderer
from .remote_browser_gateway import RemoteBrowserNetworkGateway
from .request_limits import RequestBodyLimitMiddleware


@dataclass(frozen=True)
class BrowserWorkerSettings:
    gateway_url: str
    gateway_token: str
    worker_token: str
    max_concurrent_renders: int = 1
    max_requests: int = 80
    max_total_bytes: int = 12_000_000
    max_resource_bytes: int = 3_000_000
    timeout_seconds: float = 30.0
    javascript_enabled: bool = False

    def __post_init__(self) -> None:
        if len(self.gateway_token) < 32 or len(self.worker_token) < 32:
            raise ValueError("Browser worker tokens must contain at least 32 characters")
        parsed = urlsplit(self.gateway_url)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local_http:
            raise ValueError("Remote browser gateway must use HTTPS")
        if self.max_concurrent_renders < 1 or self.max_requests < 1:
            raise ValueError("Browser worker concurrency and request limits must be positive")
        if self.max_total_bytes < 1 or self.max_resource_bytes < 1 or self.timeout_seconds <= 0:
            raise ValueError("Browser worker byte and timeout limits must be positive")

    @classmethod
    def from_env(cls) -> "BrowserWorkerSettings":
        return cls(
            gateway_url=os.getenv("BROWSER_GATEWAY_URL", ""),
            gateway_token=os.getenv("BROWSER_GATEWAY_TOKEN", ""),
            worker_token=os.getenv("BROWSER_WORKER_TOKEN", ""),
            max_concurrent_renders=int(os.getenv("BROWSER_WORKER_MAX_CONCURRENT", "1")),
            max_requests=int(os.getenv("BROWSER_WORKER_MAX_REQUESTS", "80")),
            max_total_bytes=int(os.getenv("BROWSER_WORKER_MAX_TOTAL_BYTES", "12000000")),
            max_resource_bytes=int(os.getenv("BROWSER_WORKER_MAX_RESOURCE_BYTES", "3000000")),
            timeout_seconds=float(os.getenv("BROWSER_WORKER_TIMEOUT_SECONDS", "30")),
            javascript_enabled=os.getenv("BROWSER_WORKER_JAVASCRIPT", "false").lower() == "true",
        )


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=4096)


def create_browser_worker_app(
    settings: BrowserWorkerSettings | None = None,
    *,
    renderer_override: Any = None,
) -> FastAPI:
    chosen = settings or BrowserWorkerSettings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        gateway = None
        if renderer_override is None:
            gateway = RemoteBrowserNetworkGateway(
                chosen.gateway_url,
                service_token=chosen.gateway_token,
                timeout_seconds=chosen.timeout_seconds + 5,
                max_response_bytes=4_300_000,
            )
            app.state.renderer = PlaywrightBrowserRenderer(
                gateway=gateway,
                limits=BrowserRenderLimits(
                    max_requests=chosen.max_requests,
                    max_total_bytes=chosen.max_total_bytes,
                    max_resource_bytes=chosen.max_resource_bytes,
                    timeout_seconds=chosen.timeout_seconds,
                ),
                javascript_enabled=chosen.javascript_enabled,
            )
        else:
            app.state.renderer = renderer_override
        app.state.semaphore = asyncio.Semaphore(chosen.max_concurrent_renders)
        yield
        if gateway is not None:
            await gateway.aclose()

    app = FastAPI(
        title="Isolated Chromium Worker",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=8 * 1024)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/internal/render")
    async def render(
        payload: RenderRequest,
        x_browser_worker_token: str | None = Header(default=None),
    ):
        if not x_browser_worker_token or not hmac.compare_digest(
            x_browser_worker_token.encode(), chosen.worker_token.encode()
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        async with app.state.semaphore:
            try:
                result = await asyncio.wait_for(
                    app.state.renderer.render(payload.url),
                    timeout=chosen.timeout_seconds + 5,
                )
            except asyncio.TimeoutError as exc:
                raise HTTPException(status_code=504, detail="Browser render timed out") from exc
            except Exception as exc:
                raise HTTPException(status_code=502, detail="Browser render failed") from exc
        return {
            "text": result.text,
            "content_type": result.content_type,
            "metadata": result.metadata,
        }

    return app
