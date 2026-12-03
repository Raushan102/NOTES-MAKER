"""Usage accounting: one usage_log row and one JSON log line per AI call.

User text is never logged here, and API keys are never logged anywhere.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

from app.db import SessionLocal
from app.models import UsageLog

logger = logging.getLogger("app.ai")

_ZERO = {"input_tokens": 0, "output_tokens": 0}


def extract(raw: Any) -> dict[str, int]:
    """Read token counts from a LangChain message when the provider sent them."""
    if raw is None:
        return dict(_ZERO)
    meta = getattr(raw, "usage_metadata", None)
    if isinstance(meta, dict) and meta:
        return {
            "input_tokens": int(meta.get("input_tokens") or 0),
            "output_tokens": int(meta.get("output_tokens") or 0),
        }
    response = getattr(raw, "response_metadata", None)
    if isinstance(response, dict):
        for key in ("usage", "token_usage", "usage_metadata"):
            block = response.get(key)
            if isinstance(block, dict):
                return {
                    "input_tokens": int(
                        block.get("input_tokens")
                        or block.get("prompt_tokens")
                        or block.get("prompt_token_count")
                        or 0
                    ),
                    "output_tokens": int(
                        block.get("output_tokens")
                        or block.get("completion_tokens")
                        or block.get("candidates_token_count")
                        or 0
                    ),
                }
    return dict(_ZERO)


def record(
    *,
    role: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    ok: bool,
    seconds: float,
) -> None:
    """Log one AI call. Failing to write the row never breaks the call."""
    logger.info(
        json.dumps(
            {
                "event": "ai_call",
                "role": role,
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "seconds": round(seconds, 3),
                "ok": ok,
            }
        )
    )
    try:
        with SessionLocal() as db:
            db.add(
                UsageLog(
                    day=date.today().isoformat(),
                    role=role,
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    ok=ok,
                )
            )
            db.commit()
    except Exception:
        logger.warning("could not write the usage_log row for role=%s", role)
