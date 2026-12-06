"""Temporary, read-only Gemini runtime diagnostic for the Agent Ecosystem.

Run from the agent_ecosystem project directory:
    python diagnose_gemini_runtime.py

This script makes real provider calls. Review it first and run only when you
explicitly want to spend Gemini quota. It does not edit project files.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent_ecosystem.environment import load_project_environment
from agent_ecosystem.models import ModelRegistryStore, ModelRouter
from agent_ecosystem.provider_factory import build_langchain_providers
from agent_ecosystem.runtime import build_default_agent_runtime
from agent_ecosystem.tasks import Task


CONFIG_PATH = Path("config/models.toml")
OVERALL_TIMEOUT_SECONDS = 240
MAX_WORKERS = 2
MAX_SUBTASKS = 2
MAX_VERIFICATION_ROUNDS = 1


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def emit(event: str, **fields: Any) -> None:
    print(json.dumps({
        "time": utc_now(),
        "event": event,
        **fields,
    }, ensure_ascii=False, default=str), flush=True)


class RecordingProvider:
    """Logs each logical-role provider request without logging prompt contents."""

    def __init__(self, provider_name: str, provider: Any) -> None:
        self.provider_name = provider_name
        self.provider = provider

    async def generate(self, model_id: str, request: Any) -> Any:
        started = time.monotonic()
        role = getattr(request, "role", "unknown")
        emit(
            "provider_request_started",
            role=role,
            provider=self.provider_name,
            model_id=model_id,
        )
        try:
            response = await self.provider.generate(model_id, request)
        except BaseException as exc:
            emit(
                "provider_request_failed",
                role=role,
                provider=self.provider_name,
                model_id=model_id,
                duration_seconds=round(time.monotonic() - started, 3),
                exception_type=type(exc).__name__,
                exception=str(exc)[:500],
            )
            raise
        emit(
            "provider_request_completed",
            role=role,
            provider=self.provider_name,
            model_id=model_id,
            duration_seconds=round(time.monotonic() - started, 3),
            usage=getattr(response, "usage", {}),
        )
        return response


class RecordingProviderMapping:
    """Mapping wrapper compatible with ModelRouter and ConfigDrivenProviders."""

    def __init__(self, providers: Any) -> None:
        self.providers = providers
        self.wrapped: dict[int, RecordingProvider] = {}

    def get(self, name: str, default: Any = None) -> Any:
        provider = self.providers.get(name, default)
        if provider is None:
            return default
        key = id(provider)
        if key not in self.wrapped:
            self.wrapped[key] = RecordingProvider(name, provider)
        return self.wrapped[key]


async def main() -> None:
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(
            f"Missing {CONFIG_PATH}. Run this script from the agent_ecosystem directory."
        )

    load_project_environment()
    registry_store = ModelRegistryStore(CONFIG_PATH)
    registry = registry_store.get()
    providers = build_langchain_providers(
        registry,
        registry_source=registry_store,
    )
    router = ModelRouter(
        registry_store,
        RecordingProviderMapping(providers),
    )
    runtime = build_default_agent_runtime(
        model_router=router,
        max_workers=MAX_WORKERS,
        max_subtasks=MAX_SUBTASKS,
        max_verification_rounds=MAX_VERIFICATION_ROUNDS,
    )

    task = Task(
        goal=(
            "Create a beginner-friendly lesson explaining the DDA line drawing "
            "algorithm, including its definition, steps, and a small worked example."
        ),
        input={
            "output_contract": {
                "type": "object",
                "required": ["sections"],
                "properties": {
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["title", "definition"],
                        },
                    }
                },
            }
        },
        required_capabilities=frozenset({"text"}),
        allowed_tools=frozenset(),
        retry_safe=False,
    )

    def progress(stage: str, percent: int) -> None:
        emit("runtime_progress", stage=stage, percent=percent)

    emit(
        "diagnostic_started",
        config=str(CONFIG_PATH),
        overall_timeout_seconds=OVERALL_TIMEOUT_SECONDS,
        max_workers=MAX_WORKERS,
        max_subtasks=MAX_SUBTASKS,
        max_verification_rounds=MAX_VERIFICATION_ROUNDS,
        note="Prompt contents and credentials are intentionally not logged.",
    )

    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            runtime.run(task, on_progress=progress),
            timeout=OVERALL_TIMEOUT_SECONDS,
        )
        emit(
            "diagnostic_finished",
            duration_seconds=round(time.monotonic() - started, 3),
            task_status=getattr(task.status, "value", str(task.status)),
            result_type=type(result).__name__,
            result=result,
        )
    except asyncio.TimeoutError:
        emit(
            "diagnostic_timeout",
            duration_seconds=round(time.monotonic() - started, 3),
            task_status=getattr(task.status, "value", str(task.status)),
            message="Overall runtime exceeded the diagnostic timeout.",
        )
        raise
    except BaseException as exc:
        emit(
            "diagnostic_failed",
            duration_seconds=round(time.monotonic() - started, 3),
            task_status=getattr(task.status, "value", str(task.status)),
            exception_type=type(exc).__name__,
            exception=str(exc)[:1000],
        )
        raise


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        emit("diagnostic_interrupted", message="Stopped by user.")
        raise
