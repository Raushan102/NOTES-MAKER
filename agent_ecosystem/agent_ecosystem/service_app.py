"""Private FastAPI service exposing the agent runtime to NOTES-MAKER.

The service accepts a user JWT only for the duration of a request and forwards
it to NOTES-MAKER's authenticated API. It never stores the JWT or connects to
the application database. Put this service behind a private network or trusted
application proxy; require the separate service token on every request.
"""
from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .checkpoints import SQLiteCheckpointStore
from .integrations.notes_maker_api import (
    NotesMakerAPIClient,
    NotesMakerAPIConfig,
    NotesMakerAPIError,
)
from .integrations.notes_maker_bridge import (
    NotesMakerGenerationBridge,
    NotesMakerGenerationError,
)
from .models import ModelRegistryStore, ModelRouter
from .provider_factory import build_langchain_providers
from .runtime import build_default_agent_runtime
from .browser_worker_client import BrowserWorkerClient
from .policy import ToolDefinition
from .tools import ToolExecutor
from .research import canonicalize_source_url


@dataclass(frozen=True)
class ServiceSettings:
    model_config_path: Path
    notes_maker_api_base_url: str
    service_token: str
    checkpoint_db_path: Path
    max_workers: int = 4
    max_subtasks: int = 7
    max_verification_rounds: int = 1
    max_concurrent_requests: int = 2
    task_timeout_seconds: float = 240.0
    browser_worker_url: str = ""
    browser_worker_token: str = ""

    def __post_init__(self) -> None:
        if len(self.service_token) < 32:
            raise ValueError("AGENT_ECOSYSTEM_SERVICE_TOKEN must contain at least 32 characters")
        if not self.notes_maker_api_base_url:
            raise ValueError("NOTES_MAKER_API_BASE_URL is required")
        if self.max_workers < 1 or self.max_subtasks < 1:
            raise ValueError("Worker and subtask limits must be positive")
        if self.max_verification_rounds < 0 or self.max_concurrent_requests < 1:
            raise ValueError("Verification and concurrency limits are invalid")
        if self.task_timeout_seconds <= 0:
            raise ValueError("Task timeout must be positive")
        if bool(self.browser_worker_url) != bool(self.browser_worker_token):
            raise ValueError("Browser worker URL and token must be configured together")
        if self.browser_worker_token and len(self.browser_worker_token) < 32:
            raise ValueError("Browser worker token must contain at least 32 characters")

    @classmethod
    def from_env(cls) -> "ServiceSettings":
        return cls(
            model_config_path=Path(os.getenv(
                "AGENT_ECOSYSTEM_MODEL_CONFIG", "config/models.toml"
            )),
            notes_maker_api_base_url=os.getenv("NOTES_MAKER_API_BASE_URL", ""),
            service_token=os.getenv("AGENT_ECOSYSTEM_SERVICE_TOKEN", ""),
            checkpoint_db_path=Path(os.getenv(
                "AGENT_ECOSYSTEM_CHECKPOINT_DB", "runtime/agent-ecosystem.sqlite3"
            )),
            max_workers=int(os.getenv("AGENT_ECOSYSTEM_MAX_WORKERS", "4")),
            max_subtasks=int(os.getenv("AGENT_ECOSYSTEM_MAX_SUBTASKS", "7")),
            max_verification_rounds=int(os.getenv("AGENT_ECOSYSTEM_MAX_VERIFICATION_ROUNDS", "1")),
            max_concurrent_requests=int(os.getenv("AGENT_ECOSYSTEM_MAX_CONCURRENT_REQUESTS", "2")),
            task_timeout_seconds=float(os.getenv("AGENT_ECOSYSTEM_TASK_TIMEOUT_SECONDS", "240")),
            browser_worker_url=os.getenv("BROWSER_WORKER_URL", ""),
            browser_worker_token=os.getenv("BROWSER_WORKER_TOKEN", ""),
        )


def build_generation_bridge(settings: ServiceSettings) -> NotesMakerGenerationBridge:
    """Build a runtime from trusted config and provider credentials in environment."""
    registry_store = ModelRegistryStore(settings.model_config_path)
    initial_registry = registry_store.get()
    providers = build_langchain_providers(initial_registry)
    model_router = ModelRouter(registry_store, providers)
    settings.checkpoint_db_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_store = SQLiteCheckpointStore(settings.checkpoint_db_path)
    tool_executor = ToolExecutor()
    worker_allowed_tools: frozenset[str] = frozenset()
    if settings.browser_worker_url and settings.browser_worker_token:
        browser_client = BrowserWorkerClient(
            settings.browser_worker_url,
            worker_token=settings.browser_worker_token,
            timeout_seconds=min(settings.task_timeout_seconds, 240.0),
        )

        async def render_public_page(arguments: dict[str, Any]) -> dict[str, Any]:
            import hashlib
            if set(arguments) != {"url"}:
                raise ValueError("research.browser_render accepts only the url argument")
            url = arguments.get("url")
            if not isinstance(url, str) or not url.strip() or len(url) > 4096:
                raise ValueError("research.browser_render requires a valid URL string")
            canonical_url = canonicalize_source_url(url)
            result = await browser_client.render(canonical_url)
            # Leave room for URL, citation and metadata inside BaseAgent's bounded
            # tool-result context budget; preserve a clear truncation signal.
            text_limit = 18_000
            return {
                "url": canonical_url,
                "citation_id": hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16],
                "text": result.text[:text_limit],
                "truncated": len(result.text) > text_limit,
                "content_type": result.content_type,
                "metadata": result.metadata,
            }

        tool_executor.register(
            ToolDefinition(
                name="research.browser_render",
                description=(
                    "Render and extract readable text from an approved public web page. "
                    "The separate worker and research gateway enforce destination, robots, "
                    "terms, network, request, and byte policies. Arguments: {url: string}."
                ),
                risk="medium",
            ),
            render_public_page,
        )
        worker_allowed_tools = frozenset({"research.browser_render"})

    runtime = build_default_agent_runtime(
        model_router=model_router,
        max_workers=settings.max_workers,
        max_subtasks=settings.max_subtasks,
        checkpoint_store=checkpoint_store,
        max_verification_rounds=settings.max_verification_rounds,
        tool_executor=tool_executor if worker_allowed_tools else None,
        worker_allowed_tools=worker_allowed_tools,
    )
    api = NotesMakerAPIClient(NotesMakerAPIConfig(
        base_url=settings.notes_maker_api_base_url,
        timeout_seconds=min(settings.task_timeout_seconds, 240.0),
    ))
    return NotesMakerGenerationBridge(
        api=api, task_runner=runtime.run, allowed_tools=worker_allowed_tools
    )


class GenerateTopicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: int = Field(gt=0)
    additional_instructions: str = Field(default="", max_length=8000)
    expected_content_version: int = Field(ge=0)


class _RequestBodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    """Bound service request bodies even when Content-Length is omitted."""

    def __init__(self, app, max_bytes: int = 64 * 1024) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                if int(declared) > self.max_bytes:
                    await self._reject(send)
                    return
            except ValueError:
                await self._reject(send)
                return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _RequestBodyTooLarge
            return message

        async def tracked_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLarge:
            if not response_started:
                await self._reject(send)

    @staticmethod
    async def _reject(send):
        body = b'{"detail":"Request body exceeds the private service limit"}'
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": body})


def create_app(
    settings: ServiceSettings | None = None,
    *,
    bridge_override: Any = None,
):
    chosen_settings = settings or ServiceSettings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.bridge = bridge_override or build_generation_bridge(chosen_settings)
        app.state.semaphore = asyncio.Semaphore(chosen_settings.max_concurrent_requests)
        yield

    app = FastAPI(
        title="Agent Ecosystem Private Service",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=64 * 1024)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/v1/notes/{note_id}/topics/{topic_id}/generate")
    async def generate_topic(
        note_id: int,
        topic_id: int,
        payload: GenerateTopicRequest,
        authorization: str | None = Header(default=None),
        x_agent_service_token: str | None = Header(default=None),
    ):
        if note_id < 1 or topic_id < 1:
            raise HTTPException(status_code=422, detail="Note and topic IDs must be positive")
        if not x_agent_service_token or not hmac.compare_digest(
            x_agent_service_token.encode("utf-8"),
            chosen_settings.service_token.encode("utf-8"),
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="User authentication is required")
        user_token = authorization[7:].strip()
        if not user_token or " " in user_token:
            raise HTTPException(status_code=401, detail="User authentication is required")

        try:
            async with app.state.semaphore:
                async def report_progress(stage: str, progress: int) -> None:
                    api = getattr(app.state.bridge, "api", None)
                    reporter = getattr(api, "report_generation_progress", None)
                    if reporter is None:
                        return
                    try:
                        await reporter(
                            note_id,
                            payload.job_id,
                            stage=stage,
                            progress=progress,
                            service_token=chosen_settings.service_token,
                        )
                    except Exception:
                        # Progress is best-effort; it must never abort valid generation.
                        return

                result = await asyncio.wait_for(
                    app.state.bridge.generate_topic(
                        note_id=note_id,
                        topic_id=topic_id,
                        access_token=user_token,
                        additional_instructions=payload.additional_instructions,
                        expected_content_version=payload.expected_content_version,
                        on_progress=report_progress,
                    ),
                    timeout=chosen_settings.task_timeout_seconds,
                )
            return result
        except asyncio.TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Generation timed out") from exc
        except NotesMakerAPIError as exc:
            status = exc.status_code if exc.status_code in {401, 403, 404, 409, 422} else 502
            raise HTTPException(status_code=status, detail="NOTES-MAKER API request failed") from exc
        except NotesMakerGenerationError as exc:
            raise HTTPException(status_code=502, detail="Generation failed") from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail="Generation service failed") from exc

    return app
