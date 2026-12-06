"""Read-only authenticated NOTES-MAKER API preflight for one note and topic."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from .integrations.notes_maker_api import NotesMakerAPIClient, NotesMakerAPIConfig


async def run_api_smoke(
    *, base_url: str, access_token: str, note_id: int, topic_id: int
) -> dict[str, Any]:
    api = NotesMakerAPIClient(NotesMakerAPIConfig(base_url=base_url))
    structure, topic = await asyncio.gather(
        api.get_structure(note_id, access_token=access_token),
        api.get_topic(note_id, topic_id, access_token=access_token),
    )
    if not all(isinstance(item, dict) for item in (structure, topic)):
        raise ValueError("NOTES-MAKER returned an invalid response shape")
    if structure.get("note_id") != note_id:
        raise ValueError("The structure does not belong to the requested note")
    note = structure
    if topic.get("note_id") != note_id or topic.get("topic_id") != topic_id:
        raise ValueError("The topic does not belong to the requested note")
    generation = topic.get("generation")
    if not isinstance(generation, dict):
        raise ValueError("The topic response is missing generation metadata")
    version = generation.get("content_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ValueError("The topic content version is invalid")
    return {
        "status": "passed",
        "note_id": note_id,
        "note_title": str(note.get("title") or "")[:200],
        "topic_id": topic_id,
        "topic_title": str(topic.get("title") or "")[:200],
        "content_version": version,
        "structure_loaded": True,
        "write_performed": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify authenticated note/topic reads without changing content."
    )
    parser.add_argument("--note-id", type=int, required=True)
    parser.add_argument("--topic-id", type=int, required=True)
    parser.add_argument(
        "--base-url",
        default=os.getenv("NOTES_MAKER_API_BASE_URL", ""),
        help="API origin; defaults to NOTES_MAKER_API_BASE_URL",
    )
    args = parser.parse_args(argv)
    token = os.getenv("NOTES_MAKER_USER_TOKEN", "")
    if not args.base_url:
        parser.error("Set NOTES_MAKER_API_BASE_URL or pass --base-url")
    if not token.strip():
        parser.error("Set NOTES_MAKER_USER_TOKEN in the process environment")
    if args.note_id < 1 or args.topic_id < 1:
        parser.error("Note and topic IDs must be positive integers")
    try:
        report = asyncio.run(run_api_smoke(
            base_url=args.base_url,
            access_token=token,
            note_id=args.note_id,
            topic_id=args.topic_id,
        ))
    except Exception as exc:
        # Do not print request details or credentials from transport exceptions.
        print(json.dumps({
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": "Authenticated NOTES-MAKER preflight failed",
        }, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
