"""Refresh the narration arrays inside seed_content.json from the tracers.

    python -m app.seed.build_seed

The notes and questions in the JSON are hand-written and are left untouched.
Only the "narration" list of each topic is rewritten, using
`narration_from_fact` on the facts of a fresh tracer run, so the file always
matches the tracer.
"""

from __future__ import annotations

import json

from app.seed.load_seed import SEED_FILE, build_seed_lesson


def main() -> None:
    raw = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    for item in raw["topics"]:
        tracer_key = item.get("tracer_key")
        if not tracer_key:
            item["narration"] = []
            continue
        lesson = build_seed_lesson(tracer_key, item.get("inputs") or {})
        item["narration"] = [step["narration"] for step in lesson["steps"]]
    SEED_FILE.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = {item["slug"]: len(item["narration"]) for item in raw["topics"]}
    print(f"seed_content.json updated: {counts}")


if __name__ == "__main__":
    main()
