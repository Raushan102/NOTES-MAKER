"""Check a note JSON document before it is stored or served.

The builder is deterministic, so this is a safety net: it proves that no
script, style, event handler or unknown markup can get into a note.
"""

from __future__ import annotations

import re
from typing import Any

ALLOWED_TAGS = {
    "main", "section", "div", "span", "p", "h1", "h2", "h3", "h4", "ul", "ol", "li",
    "strong", "em", "code", "pre", "br", "hr", "table", "thead", "tbody", "tr", "th", "td",
    "details", "summary", "a", "img",
}  # fmt: skip
ALLOWED_ATTRS = {"class", "id", "colspan", "rowspan", "href", "src", "alt", "open"}
NODE_KEYS = {"tag", "attrs", "text", "children", "comment", "svg", "animation", "fallback"}
PRIORITIES = {"red", "yellow", "black", "mixed"}
MAX_CSS_CHARS = 60_000
_URL = re.compile(r"^https://", re.IGNORECASE)
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")


def verify_note(note: dict[str, Any], *, allow_svg: bool = False) -> list[str]:
    """Return a list of problems. An empty list means the note is valid."""
    issues: list[str] = []

    if note.get("version") != 2:
        issues.append("version must be 2")
    if not isinstance(note.get("title"), str) or not note["title"].strip():
        issues.append("title must be a non-empty string")

    links = note.get("links", [])
    if not isinstance(links, list) or not all(isinstance(link, str) and _URL.match(link) for link in links):
        issues.append("links must be a list of https URLs")

    css = note.get("css", "")
    if not isinstance(css, str):
        issues.append("css must be a string")
    else:
        lowered = css.lower()
        if len(css) > MAX_CSS_CHARS:
            issues.append("css is too long")
        for bad in ("@import", "javascript:", "expression(", "</style", "<script"):
            if bad in lowered:
                issues.append(f"css must not contain {bad}")

    ids: set[str] = set()
    body = note.get("body")
    if not isinstance(body, list) or not body:
        issues.append("body must be a non-empty list")
        body = []
    for node in body:
        _check_node(node, ids, issues, allow_svg, "body")

    seen_topics: set[str] = set()
    for topic in note.get("topics", []):
        topic_id = topic.get("id") if isinstance(topic, dict) else None
        if not topic_id or not isinstance(topic_id, str):
            issues.append("every topic needs an id")
            continue
        if topic_id in seen_topics:
            issues.append(f"topic id {topic_id} is listed twice")
        seen_topics.add(topic_id)
        if topic_id not in ids:
            issues.append(f"topic id {topic_id} has no element with that id in the body")
        if not topic.get("title"):
            issues.append(f"topic {topic_id} needs a title")
        if topic.get("priority", "black") not in PRIORITIES:
            issues.append(f"topic {topic_id} has an unknown priority")
    return issues


def _check_node(node: Any, ids: set[str], issues: list[str], allow_svg: bool, where: str) -> None:
    if isinstance(node, str):
        return
    if not isinstance(node, dict):
        issues.append(f"{where}: a node must be a string or an object")
        return
    unknown = set(node) - NODE_KEYS
    if unknown:
        issues.append(f"{where}: unknown node keys {sorted(unknown)}")

    if "comment" in node and len(node) == 1:
        return
    if "svg" in node:
        if not allow_svg:
            issues.append(f"{where}: svg nodes are not allowed in generated notes")
        return
    if "animation" in node:
        animation = node["animation"]
        if not isinstance(animation, dict) or not _SLUG.match(str(animation.get("slug", ""))):
            issues.append(f"{where}: animation needs a valid slug")
        fallback = node.get("fallback")
        if fallback is None:
            issues.append(f"{where}: animation needs a fallback element")
        else:
            _check_node(fallback, ids, issues, allow_svg, f"{where}>fallback")
        return

    tag = node.get("tag")
    if tag not in ALLOWED_TAGS:
        issues.append(f"{where}: tag {tag!r} is not allowed")
        return
    for name, value in (node.get("attrs") or {}).items():
        label = f"{where}>{tag}"
        if name.lower().startswith("on"):
            issues.append(f"{label}: event handler attributes are not allowed")
        elif name not in ALLOWED_ATTRS:
            issues.append(f"{label}: attribute {name!r} is not allowed")
        elif not isinstance(value, str):
            issues.append(f"{label}: attribute {name!r} must be a string")
        elif name in {"href", "src"} and not _URL.match(value):
            issues.append(f"{label}: {name} must be an https URL")
        elif name == "id":
            if value in ids:
                issues.append(f"{label}: id {value!r} is used twice")
            ids.add(value)
    if "text" in node and "children" in node:
        issues.append(f"{where}>{tag}: use text or children, not both")
    if "text" in node and not isinstance(node["text"], str):
        issues.append(f"{where}>{tag}: text must be a string")
    for child in node.get("children") or []:
        _check_node(child, ids, issues, allow_svg, f"{where}>{tag}")
