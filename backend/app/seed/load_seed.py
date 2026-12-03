"""Load the prepared seed content.

    python -m app.seed.load_seed            # load topics and content (status 'fallback')
    python -m app.seed.load_seed --force    # also replace content that was approved by the AI

The narration of every seed lesson is produced by `narration_from_fact` from
the facts of a fresh tracer run, so it always lines up with the tracer steps.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.schemas.lesson import TraceLesson
from app.schemas.notes import Notes
from app.schemas.quiz import QuestionSet
from app.tracers.registry import get_tracer

SEED_FILE = Path(__file__).resolve().parent / "seed_content.json"


def narration_from_fact(fact: str, index: int, total: int) -> str:
    """Seed narration for one step: its fact, with a short opening and closing.

    The numbers in the narration are exactly the numbers of the step's fact,
    so the narration can never disagree with the trace.
    """
    text = fact.strip()
    if index == 0:
        text = f"Let's start. {text}"
    if index == total - 1:
        text = f"{text} That finishes the run."
    if len(text) > 220:
        text = text[:217].rstrip() + "..."
    return text


@dataclass(frozen=True)
class SeedTopic:
    slug: str
    title: str
    unit_title: str | None
    position: int
    prerequisites: list[str]
    tracer_key: str | None
    inputs: dict[str, Any]
    notes: dict[str, Any]
    questions: list[dict[str, Any]]
    lesson: dict[str, Any] | None

    @property
    def narration(self) -> list[str]:
        return [step["narration"] for step in self.lesson["steps"]] if self.lesson else []


def build_seed_lesson(tracer_key: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """Run the tracer and attach narration built from the facts."""
    tracer = get_tracer(tracer_key)
    if tracer is None:
        raise ValueError(f"seed refers to an unknown tracer: {tracer_key!r}")
    steps = tracer.trace(**inputs)
    narrated = [
        {**step, "narration": narration_from_fact(step["fact"], index, len(steps))}
        for index, step in enumerate(steps)
    ]
    payload = {"title": tracer.title, "code": tracer.code, "steps": narrated}
    return TraceLesson.model_validate(payload).model_dump()


def load_seed_bundle(path: Path = SEED_FILE) -> list[SeedTopic]:
    """Read seed_content.json, validate it and attach the tracer lessons."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    topics: list[SeedTopic] = []
    for position, item in enumerate(raw["topics"], start=1):
        notes = Notes.model_validate(item["notes"]).model_dump()
        questions = [
            question.model_dump()
            for question in QuestionSet.model_validate({"questions": item["questions"]}).questions
        ]
        tracer_key = item.get("tracer_key")
        inputs = item.get("inputs") or {}
        lesson = build_seed_lesson(tracer_key, inputs) if tracer_key else None
        topics.append(
            SeedTopic(
                slug=item["slug"],
                title=item["title"],
                unit_title=item.get("unit_title"),
                position=item.get("position", position),
                prerequisites=list(item.get("prerequisites") or []),
                tracer_key=tracer_key,
                inputs=inputs,
                notes=notes,
                questions=questions,
                lesson=lesson,
            )
        )
    return topics


def load_seed(force: bool = False) -> dict[str, Any]:
    """Write the seed topics and content into the database."""
    from sqlalchemy import select

    from app.db import SessionLocal, init_db
    from app.models import Topic
    from app.services import content as content_service

    init_db()
    bundle = load_seed_bundle()
    written = 0
    skipped: list[str] = []
    with SessionLocal() as db:
        for entry in bundle:
            topic = db.scalar(select(Topic).where(Topic.slug == entry.slug))
            if topic is None:
                topic = Topic(slug=entry.slug)
                db.add(topic)
            topic.title = entry.title
            topic.unit_title = entry.unit_title
            topic.position = entry.position
            topic.prerequisites = entry.prerequisites
            topic.tracer_key = entry.tracer_key
            db.flush()
            items: list[tuple[str, dict[str, Any]]] = [("notes", entry.notes)]
            if entry.lesson is not None:
                items.append(("lesson", entry.lesson))
            items.append(("questions", {"questions": entry.questions}))
            for kind, data in items:
                if not force and content_service.has_approved(db, topic.id, kind):
                    skipped.append(f"{entry.slug}:{kind}")
                    continue
                content_service.save_content(
                    db, topic.id, kind, data, status="fallback", model_used="seed", changed_by="seed"
                )
                written += 1
        db.commit()
    return {"topics": len(bundle), "content_written": written, "skipped": skipped}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Load the seed topics and fallback content.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace content that was approved by the AI as well",
    )
    args = parser.parse_args()
    result = load_seed(force=args.force)
    print(f"loaded {result['topics']} topics, wrote {result['content_written']} content rows")
    if result["skipped"]:
        print("kept approved content for: " + ", ".join(result["skipped"]))


if __name__ == "__main__":
    main()
