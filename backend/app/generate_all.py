"""Generate the four demo topics with the configured model.

    python -m app.generate_all               # replace the seed content in the database
    python -m app.generate_all --only binary-search   # one topic only (a quick, cheap test)
    python -m app.generate_all --write-seed  # also write approved notes and questions into seed_content.json

Every topic goes through the content graph. A topic is replaced only when
every check passes (status 'approved'); a topic that fails keeps its seed
content as the fallback.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.db import SessionLocal
from app.seed.load_seed import SEED_FILE, load_seed
from app.services import content as content_service
from app.tracers.registry import tracer_keys


def _print_progress(stage: str, percent: int) -> None:
    print(f"    {percent:>3}%  {stage}", flush=True)


def _write_seed(approved: set[str]) -> None:
    """Copy the approved notes and questions into seed_content.json."""
    raw = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        for item in raw["topics"]:
            if item["slug"] not in approved:
                continue
            topic = content_service.topic_by_slug(db, item["slug"])
            notes = content_service.current_content(db, topic.id, "notes")
            questions = content_service.current_content(db, topic.id, "questions")
            if notes is not None:
                item["notes"] = notes.data
            if questions is not None:
                item["questions"] = questions.data.get("questions", [])
    SEED_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"seed_content.json updated for: {', '.join(sorted(approved))}")


async def generate_all(slugs: list[str]) -> dict[str, str]:
    results: dict[str, str] = {}
    for slug in slugs:
        print(f"[{slug}] generating", flush=True)
        try:
            state = await content_service.generate_for_topic(slug, report=_print_progress)
        except Exception as exc:  # keep going: one topic failing must not stop the others
            results[slug] = "failed"
            print(f"[{slug}] FAILED: {exc}", flush=True)
            continue
        results[slug] = str(state.get("status", "unknown"))
        print(f"[{slug}] {results[slug]}: {state.get('message', '')}", flush=True)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate all demo topics through the content graph.")
    parser.add_argument(
        "--write-seed",
        action="store_true",
        help="also copy the approved notes and questions into seed_content.json",
    )
    parser.add_argument(
        "--only",
        action="append",
        metavar="SLUG",
        help="generate only this topic (repeat the option for more than one)",
    )
    args = parser.parse_args()

    slugs = tracer_keys()
    if args.only:
        unknown = [slug for slug in args.only if slug not in slugs]
        if unknown:
            parser.error(f"unknown topic: {', '.join(unknown)}. Choose from: {', '.join(slugs)}")
        slugs = [slug for slug in slugs if slug in args.only]

    load_seed()  # make sure the topics and the fallback content exist
    results = asyncio.run(generate_all(slugs))
    approved = {slug for slug, status in results.items() if status == "approved"}
    print("\nsummary:")
    for slug, status in results.items():
        print(f"  {slug}: {status}")
    if args.write_seed and approved:
        _write_seed(approved)
    if len(approved) != len(results):
        print("\nSome topics were not approved; their seed content is still in place.")
        sys.exit(1)
    print("\nAll topics were approved and now replace the seed content in the database.")


if __name__ == "__main__":
    main()
