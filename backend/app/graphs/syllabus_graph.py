"""Syllabus graph: pasted text -> units and topics, saved to the topics table.

    clean_text -> extract_topics (AI, structured output) -> map_slugs
      -> dedupe -> order_topics -> plan_time -> save_topics

Every step after extract_topics is plain code. A topic that matches one of the
four known slugs gets that slug and its tracer; any other topic is kept with
no tracer. A time plan is added only when a deadline or weekly hours were given.

Saving never deletes. The topics of the newest syllabus are marked active and
every other topic is marked inactive; its content and progress stay.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import date, timedelta
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.errors import AIError
from app.llm import prompts
from app.llm.reasons import log_fallback, reason_code
from app.llm.retry import call_structured
from app.models import STUDENT_ID, Syllabus, Topic
from app.schemas.topics import TopicList

logger = logging.getLogger("app.syllabus")

MAX_SYLLABUS_CHARS = 20_000
HOURS_PER_TOPIC = 2.0

# The topics this demo can animate: slug -> title.
KNOWN_TOPICS: dict[str, str] = {
    "linear-search": "Linear Search",
    "binary-search": "Binary Search",
    "bubble-sort": "Bubble Sort",
    "bst-insert-traversal": "BST Insert and In-order Traversal",
}

# Prerequisites among the known topics that hold whatever the syllabus says.
KNOWN_PREREQUISITES: dict[str, list[str]] = {
    "linear-search": [],
    "binary-search": ["linear-search"],
    "bubble-sort": [],
    "bst-insert-traversal": [],
}

# Checked in this order, so "binary search tree" wins over "binary search".
_SLUG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "bst-insert-traversal",
        re.compile(r"\bbinary search trees?\b|\bbsts?\b|\bin[- ]?order\b|\btree traversals?\b"),
    ),
    ("binary-search", re.compile(r"\bbinary search(?:es|ing)?\b")),
    ("linear-search", re.compile(r"\b(?:linear|sequential) search(?:es|ing)?\b")),
    ("bubble-sort", re.compile(r"\bbubble sort(?:s|ing)?\b")),
]

_UNIT_RE = re.compile(
    r"^(?:unit|module|chapter|week|section|part)\b\s*(?:\d+|[IVXivx]+)?\s*[:.\-–]?\s*(.*)$",
    re.IGNORECASE,
)

# A line that opens a course, such as "CS201 Data Structures and Algorithms".
_COURSE_CODE_RE = re.compile(r"^[A-Za-z]{2,5}[- ]?\d{2,4}\b")

# A part of a line is kept as an unknown topic only when it reads like a title.
MAX_TOPIC_WORDS = 8
MAX_TOPIC_CHARS = 80


class SyllabusState(TypedDict, total=False):
    text: str
    deadline: str | None  # ISO date
    hours_per_week: float | None
    cleaned: str
    extracted: dict[str, Any] | None
    topics: list[dict[str, Any]]
    units: list[dict[str, Any]]
    source: str
    message: str | None
    reason: str | None
    syllabus_id: int | None


def initial_state(
    text: str, deadline: date | None = None, hours_per_week: float | None = None
) -> SyllabusState:
    return {
        "text": text,
        "deadline": deadline.isoformat() if deadline else None,
        "hours_per_week": hours_per_week,
        "cleaned": "",
        "extracted": None,
        "topics": [],
        "units": [],
        "source": "ai",
        "message": None,
        "reason": None,
        "syllabus_id": None,
    }


# --- plain helpers -----------------------------------------------------------


def known_slug(title: str) -> str | None:
    lowered = re.sub(r"[-_/]", " ", title.lower())
    for slug, pattern in _SLUG_PATTERNS:
        if pattern.search(lowered):
            return slug
    return None


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:80] or "topic"


def _topic_key(title: str) -> str:
    """The slug a title will get, used to spot duplicates."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def _is_topic_title(text: str) -> bool:
    """True when a piece of a line reads like the title of a topic."""
    return (
        0 < len(text) <= MAX_TOPIC_CHARS
        and 0 < len(text.split()) <= MAX_TOPIC_WORDS
        and ":" not in text
        and any(char.isalpha() for char in text)
    )


def keyword_extract(text: str) -> dict[str, Any]:
    """Fallback when the AI is unavailable: read units and topics from the text.

    A line that starts with Unit / Module / Chapter / Week opens a unit. Every
    other line is split on commas and semicolons. A part that names one of the
    known topics gets that topic; any other part that reads like a title is
    kept as a topic of its own, with no tracer. If the text holds no topic at
    all, the four known topics are returned so the demo still has something
    to show.
    """
    units: list[dict[str, Any]] = []
    current: dict[str, Any] = {"title": "Topics", "topics": []}
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = re.sub(r"^\d+[.)]\s+", "", raw_line.strip(" \t-*•>"))
        if not line or line.endswith(":") or _COURSE_CODE_RE.match(line):
            continue
        match = _UNIT_RE.match(line)
        is_unit = bool(match and match.group(1))
        if is_unit:
            if current["topics"]:
                units.append(current)
            heading = match.group(1).split(":")[0].strip() or line
            current = {"title": heading, "topics": []}
            line = match.group(1)
        for part in re.split(r"[,;]", line):
            part = part.strip()
            slug = known_slug(part)
            if slug:
                if slug not in seen:
                    current["topics"].append({"title": KNOWN_TOPICS[slug], "prerequisites": []})
                    seen.add(slug)
            elif not is_unit and _is_topic_title(part) and _topic_key(part) not in seen:
                current["topics"].append(
                    {"title": part[:1].upper() + part[1:], "prerequisites": []}
                )
                seen.add(_topic_key(part))
    if current["topics"]:
        units.append(current)
    if not units:
        units = [
            {
                "title": "Data Structures and Algorithms",
                "topics": [{"title": title, "prerequisites": []} for title in KNOWN_TOPICS.values()],
            }
        ]
    return {"units": units}


def order_by_prerequisites(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Topological order that keeps the syllabus order wherever it can."""
    index = {topic["slug"]: position for position, topic in enumerate(topics)}
    incoming: dict[str, int] = {slug: 0 for slug in index}
    followers: dict[str, list[str]] = {slug: [] for slug in index}
    for topic in topics:
        for prerequisite in topic["prerequisites"]:
            if prerequisite in index and prerequisite != topic["slug"] and topic["slug"] not in followers[prerequisite]:
                followers[prerequisite].append(topic["slug"])
                incoming[topic["slug"]] += 1
    ready = sorted((slug for slug, count in incoming.items() if count == 0), key=index.get)
    ordered: list[str] = []
    while ready:
        slug = ready.pop(0)
        ordered.append(slug)
        for follower in followers[slug]:
            incoming[follower] -= 1
            if incoming[follower] == 0:
                ready.append(follower)
                ready.sort(key=index.get)
    # A cycle leaves some topics out; keep them in their original order.
    ordered.extend(slug for slug in index if slug not in ordered)
    by_slug = {topic["slug"]: topic for topic in topics}
    return [by_slug[slug] for slug in ordered]


def plan_dates(
    count: int,
    deadline: date | None,
    hours_per_week: float | None,
    today: date | None = None,
) -> tuple[list[date | None], str | None]:
    """An even plan: one date per topic, in order.

    No deadline and no hours -> no dates at all.
    Hours only -> the weeks needed at HOURS_PER_TOPIC per topic.
    Deadline only -> the window ends on the deadline.
    Both -> the earlier of the two windows, so the plan finishes in time.
    """
    if deadline is None and hours_per_week is None:
        return [None] * count, None
    if count == 0:
        return [], None
    start = today or date.today()
    window: int | None = None
    if hours_per_week:
        weeks = math.ceil(count * HOURS_PER_TOPIC / hours_per_week)
        window = max(weeks * 7, count)
    note: str | None = None
    if deadline is not None:
        until_deadline = (deadline - start).days
        if until_deadline < count:
            note = (
                "The deadline is too close for an even plan, so one topic is planned per day."
            )
            return [start + timedelta(days=offset + 1) for offset in range(count)], note
        window = until_deadline if window is None else min(window, until_deadline)
    assert window is not None
    return [
        start + timedelta(days=math.ceil((position + 1) * window / count))
        for position in range(count)
    ], note


# --- nodes -------------------------------------------------------------------


def clean_text(state: SyllabusState) -> dict[str, Any]:
    """Plain code: drop control characters, tidy spacing, cap the length."""
    text = state["text"]
    text = "".join(char if char.isprintable() or char in "\n\t" else " " for char in text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return {"cleaned": cleaned[:MAX_SYLLABUS_CHARS]}


async def extract_topics(state: SyllabusState) -> dict[str, Any]:
    """AI: units and topics, as a validated TopicList."""
    try:
        result = await call_structured(
            "notes",
            prompts.SYSTEM_SYLLABUS,
            prompts.syllabus_user_message(state["cleaned"]),
            TopicList,
        )
    except AIError as exc:
        if not get_settings().use_seed_fallback:
            raise
        log_fallback(logger, "syllabus parsing", exc)
        return {
            "extracted": keyword_extract(state["cleaned"]),
            "source": "fallback",
            "reason": reason_code(exc),
            "message": (
                f"The AI could not read the syllabus ({exc}), "
                "so the topics were read from the text by name."
            ),
        }
    return {"extracted": result.model_dump(), "source": "ai"}


def map_slugs(state: SyllabusState) -> dict[str, Any]:
    """Plain code: give every topic a slug, a tracer key and prerequisites."""
    extracted = state.get("extracted") or {"units": []}
    titles: list[str] = []
    for unit in extracted["units"]:
        titles.extend(topic["title"] for topic in unit["topics"])
    slug_of_title = {title: known_slug(title) or slugify(title) for title in titles}
    all_slugs = set(slug_of_title.values())

    topics: list[dict[str, Any]] = []
    for unit in extracted["units"]:
        for item in unit["topics"]:
            slug = slug_of_title[item["title"]]
            prerequisites = [
                slug_of_title[title]
                for title in item.get("prerequisites", [])
                if title in slug_of_title
            ]
            prerequisites.extend(KNOWN_PREREQUISITES.get(slug, []))
            topics.append(
                {
                    "slug": slug,
                    "title": item["title"],
                    "unit_title": unit["title"],
                    "tracer_key": slug if slug in KNOWN_PREREQUISITES else None,
                    "prerequisites": [],
                    "active": True,
                    "_prerequisites": prerequisites,
                }
            )
    for topic in topics:
        seen: list[str] = []
        for prerequisite in topic.pop("_prerequisites"):
            if prerequisite in all_slugs and prerequisite != topic["slug"] and prerequisite not in seen:
                seen.append(prerequisite)
        topic["prerequisites"] = seen
    return {"topics": topics}


def dedupe(state: SyllabusState) -> dict[str, Any]:
    """Plain code: one entry per slug, keeping the first."""
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for topic in state.get("topics", []):
        if topic["slug"] in seen:
            continue
        seen.add(topic["slug"])
        unique.append(topic)
    return {"topics": unique}


def order_topics(state: SyllabusState) -> dict[str, Any]:
    """Plain code: prerequisites first, then number the positions."""
    ordered = order_by_prerequisites(state.get("topics", []))
    for position, topic in enumerate(ordered, start=1):
        topic["position"] = position
    return {"topics": ordered}


def plan_time(state: SyllabusState) -> dict[str, Any]:
    """Plain code: an even date per topic, only when a deadline or hours were given."""
    deadline = date.fromisoformat(state["deadline"]) if state.get("deadline") else None
    topics = state.get("topics", [])
    dates, note = plan_dates(len(topics), deadline, state.get("hours_per_week"))
    for topic, planned in zip(topics, dates):
        topic["planned_date"] = planned.isoformat() if planned else None
    message = state.get("message")
    if note:
        message = f"{message} {note}".strip() if message else note
    return {"topics": topics, "message": message}


def save_topics(state: SyllabusState) -> dict[str, Any]:
    """Plain code: the topics of this syllabus become the active list.

    A topic that is not in it is marked inactive. Its row, content and progress
    stay, so a shorter syllabus never deletes anything.
    """
    topics = state.get("topics", [])
    deadline = date.fromisoformat(state["deadline"]) if state.get("deadline") else None
    with SessionLocal() as db:
        syllabus = Syllabus(
            student_id=STUDENT_ID,
            text=state["cleaned"],
            deadline=deadline,
            hours_per_week=state.get("hours_per_week"),
            source=state.get("source", "ai"),
        )
        db.add(syllabus)
        db.flush()
        existing = {row.slug: row for row in db.scalars(select(Topic)).all()}
        keep: set[str] = set()
        for item in topics:
            row = existing.get(item["slug"]) or Topic(slug=item["slug"])
            row.title = item["title"]
            row.unit_title = item["unit_title"]
            row.position = item["position"]
            row.prerequisites = item["prerequisites"]
            row.tracer_key = item["tracer_key"]
            row.planned_date = (
                date.fromisoformat(item["planned_date"]) if item.get("planned_date") else None
            )
            row.syllabus_id = syllabus.id
            row.active = True
            db.add(row)
            keep.add(item["slug"])
        for slug, row in existing.items():
            if slug not in keep:
                row.active = False
        db.commit()
        return {"syllabus_id": syllabus.id}


def group_units(state: SyllabusState) -> dict[str, Any]:
    """Plain code: group the ordered topics back into units."""
    units: list[dict[str, Any]] = []
    by_title: dict[str, dict[str, Any]] = {}
    for topic in state.get("topics", []):
        title = topic.get("unit_title") or "Topics"
        unit = by_title.get(title)
        if unit is None:
            unit = {"title": title, "topics": []}
            by_title[title] = unit
            units.append(unit)
        unit["topics"].append(topic)
    return {"units": units}


def build_syllabus_graph() -> Any:
    graph = StateGraph(SyllabusState)
    graph.add_node("clean_text", clean_text)
    graph.add_node("extract_topics", extract_topics)
    graph.add_node("map_slugs", map_slugs)
    graph.add_node("dedupe", dedupe)
    graph.add_node("order_topics", order_topics)
    graph.add_node("plan_time", plan_time)
    graph.add_node("save_topics", save_topics)
    graph.add_node("group_units", group_units)

    graph.add_edge(START, "clean_text")
    graph.add_edge("clean_text", "extract_topics")
    graph.add_edge("extract_topics", "map_slugs")
    graph.add_edge("map_slugs", "dedupe")
    graph.add_edge("dedupe", "order_topics")
    graph.add_edge("order_topics", "plan_time")
    graph.add_edge("plan_time", "save_topics")
    graph.add_edge("save_topics", "group_units")
    graph.add_edge("group_units", END)
    return graph.compile()


syllabus_graph = build_syllabus_graph()


async def run_syllabus(
    text: str, deadline: date | None = None, hours_per_week: float | None = None
) -> SyllabusState:
    return await syllabus_graph.ainvoke(initial_state(text, deadline, hours_per_week))
