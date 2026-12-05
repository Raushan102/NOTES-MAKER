"""Explicitly opt-in, single-request smoke test for a configured real model.

This validates provider credentials, adapter setup, and logical-role routing.
It intentionally sends one short prompt and can incur provider charges.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

from .environment import load_project_environment
from .models import ModelRegistry, ModelRequest, ModelRouter
from .provider_factory import build_langchain_providers
from .recovery import safe_error_message


async def run_model_smoke(
    *, config_path: str | Path, role: str, prompt: str
) -> dict[str, Any]:
    registry = ModelRegistry.from_toml(config_path)
    providers = build_langchain_providers(registry)
    router = ModelRouter(registry, providers)
    response = await router.generate(ModelRequest(
        role=role,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are validating a model connection. Answer the user's simple "
                    "request directly and briefly. Do not call tools."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        required_capabilities=frozenset({"text"}),
        temperature=0,
        max_output_tokens=96,
    ))
    return {
        "status": "passed",
        "role": role,
        "provider": response.provider,
        "model_id": response.model_id,
        "model_key": response.metadata.get("model_key"),
        "fallback_used": bool(response.metadata.get("fallback_used", False)),
        "usage": response.usage,
        "response_preview": response.content[:1000],
    }


def main(argv: list[str] | None = None) -> int:
    load_project_environment()
    parser = argparse.ArgumentParser(
        description="Send one bounded test request through a configured model role."
    )
    parser.add_argument(
        "--config", default="config/models.toml",
        help="Trusted model registry TOML path (default: config/models.toml)",
    )
    parser.add_argument("--role", default="worker", help="Logical role to test")
    parser.add_argument(
        "--prompt", default="Reply with exactly: model connection works",
        help="Short, non-sensitive test prompt",
    )
    parser.add_argument(
        "--confirm-provider-call", action="store_true",
        help="Confirm that one real provider request may incur charges.",
    )
    args = parser.parse_args(argv)
    if not args.confirm_provider_call:
        parser.error("A real provider call is disabled; pass --confirm-provider-call explicitly")
    if not args.prompt.strip() or len(args.prompt) > 500:
        parser.error("The smoke-test prompt must contain 1 to 500 characters")
    try:
        report = asyncio.run(run_model_smoke(
            config_path=args.config,
            role=args.role,
            prompt=args.prompt,
        ))
    except Exception as exc:
        logging.error("Model smoke test failed: %s: %s", type(exc).__name__, safe_error_message(exc)[:500])
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
