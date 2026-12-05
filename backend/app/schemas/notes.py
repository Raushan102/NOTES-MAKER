"""Schemas for notes, remedial notes and the lesson response."""

from __future__ import annotations

from datetime import datetime
import ipaddress
import re
import xml.etree.ElementTree as ET
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.schemas.lesson import TraceLesson
from app.schemas.quiz import Question



_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_SVG_ANIMATION_TAGS = {"animate", "animateTransform", "animateMotion", "set"}
_SVG_TAGS = {
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline",
    "polygon", "text", "tspan", "defs", "linearGradient", "radialGradient",
    "stop", "clipPath", "mask", "marker", "pattern", "symbol", "use",
    "title", "desc", "animate", "animateTransform", "animateMotion", "mpath", "set",
}
_SVG_ATTRIBUTES = {
    "id", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "viewBox", "preserveAspectRatio", "d", "points",
    "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width",
    "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset",
    "stroke-opacity", "opacity", "transform", "font-size", "font-family",
    "font-weight", "text-anchor", "dominant-baseline", "alignment-baseline",
    "letter-spacing", "word-spacing", "offset", "stop-color", "stop-opacity",
    "gradientUnits", "gradientTransform", "spreadMethod", "clip-path", "clipPathUnits",
    "mask", "maskUnits", "maskContentUnits", "marker-start", "marker-mid",
    "marker-end", "markerUnits", "markerWidth", "markerHeight", "refX", "refY",
    "orient", "patternUnits", "patternContentUnits", "patternTransform",
    "aria-label", "role", "focusable", "tabindex", "href",
    "attributeName", "from", "to", "by", "values", "dur", "begin",
    "repeatCount", "calcMode", "keyTimes", "keySplines", "additive",
    "accumulate", "type",
}
_SVG_ANIMATABLE_ATTRIBUTES = {
    "x", "y", "cx", "cy", "r", "rx", "ry", "width", "height",
    "opacity", "fill", "stroke", "stroke-width", "transform", "d", "points",
}


def _validate_safe_svg(source: str, *, animated: bool) -> str:
    """Accept a small, script-free SVG subset with fragment-only references."""
    if len(source) > 12_000:
        raise ValueError("SVG source cannot exceed 12,000 characters")
    upper = source.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ValueError("SVG document types and entities are not allowed")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ValueError("SVG source must be well-formed XML") from exc
    if root.tag != f"{{{_SVG_NS}}}svg":
        raise ValueError("SVG root must use the W3C SVG namespace")
    values = root.attrib.get("viewBox", "").replace(",", " ").split()
    if len(values) != 4:
        raise ValueError("SVG root must include a four-number viewBox")
    try:
        x, y, width, height = (float(item) for item in values)
    except ValueError as exc:
        raise ValueError("SVG viewBox values must be numeric") from exc
    if not all(map(lambda value: value == value and abs(value) != float("inf"), (x, y, width, height))):
        raise ValueError("SVG viewBox values must be finite")
    if width <= 0 or height <= 0:
        raise ValueError("SVG viewBox dimensions must be positive")

    contains_animation = False
    for element in root.iter():
        if not isinstance(element.tag, str) or not element.tag.startswith(f"{{{_SVG_NS}}}"):
            raise ValueError("SVG contains an unsupported XML namespace")
        tag = element.tag.rsplit("}", 1)[-1]
        if tag not in _SVG_TAGS:
            raise ValueError(f"SVG element '{tag}' is not allowed")
        contains_animation = contains_animation or tag in _SVG_ANIMATION_TAGS
        for raw_name, raw_value in element.attrib.items():
            namespace = raw_name[1:].split("}", 1)[0] if raw_name.startswith("{") else None
            name = raw_name.rsplit("}", 1)[-1]
            if namespace not in (None, _XLINK_NS) or name not in _SVG_ATTRIBUTES:
                raise ValueError(f"SVG attribute '{name}' is not allowed")
            value = str(raw_value).strip()
            lowered = value.casefold()
            if "javascript:" in lowered or "data:" in lowered:
                raise ValueError("SVG cannot contain executable or embedded data URLs")
            if name == "href" and not re.fullmatch(r"#[A-Za-z_][A-Za-z0-9_.:-]*", value):
                raise ValueError("SVG references must point to an internal fragment")
            if "url(" in lowered:
                references = re.findall(r"url\((.*?)\)", value, flags=re.IGNORECASE)
                if not references or any(
                    not re.fullmatch(r"\s*['\"]?#[A-Za-z_][A-Za-z0-9_.:-]*['\"]?\s*", item)
                    for item in references
                ):
                    raise ValueError("SVG paint and clip references must be internal fragments")
            if name == "attributeName" and value not in _SVG_ANIMATABLE_ATTRIBUTES:
                raise ValueError("SVG animation targets an unsupported attribute")
            if name == "begin" and not re.fullmatch(
                r"(?:\d+(?:\.\d+)?(?:ms|s)|indefinite)(?:\s*;\s*(?:\d+(?:\.\d+)?(?:ms|s)|indefinite))*",
                value,
            ):
                raise ValueError("SVG animation begin values must be time-based")
            if name == "dur" and not re.fullmatch(r"\d+(?:\.\d+)?(?:ms|s)", value):
                raise ValueError("SVG animation duration must be time-based")
            if name == "repeatCount" and not re.fullmatch(r"(?:\d+(?:\.\d+)?|indefinite)", value):
                raise ValueError("SVG animation repeatCount is invalid")
    if animated and not contains_animation:
        raise ValueError("Animated SVG must contain an explicit animation element")
    if not animated and contains_animation:
        raise ValueError("Static SVG fallback cannot contain animation elements")
    return source


class ReferenceImageVisual(BaseModel):
    """An externally hosted reference image with source and license attribution."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["reference_image"]
    citation_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    url: HttpUrl
    source_url: HttpUrl
    source_title: str = Field(min_length=3, max_length=300)
    alt_text: str = Field(min_length=5, max_length=300)
    license: str = Field(min_length=2, max_length=120)
    creator: str | None = Field(default=None, max_length=200)
    license_url: HttpUrl | None = None

    @field_validator("url", "source_url", "license_url")
    @classmethod
    def require_public_https_attribution_urls(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is None:
            return value
        if value.scheme != "https":
            raise ValueError("Reference image and attribution URLs must use HTTPS")
        parsed = urlsplit(str(value))
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError("Reference image and attribution URLs cannot contain credentials or custom ports")
        if (
            host in {"localhost", "localhost.localdomain"}
            or host.endswith((".localhost", ".local", ".internal"))
        ):
            raise ValueError("Reference image URLs must use public hosts")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError("Reference image URLs cannot target private or special-use IP addresses")
        return value

    @field_validator("license")
    @classmethod
    def require_known_license_terms(cls, value: str) -> str:
        if value.strip().casefold() in {"unknown", "unspecified", "not known"}:
            raise ValueError("Reference image license must be identified")
        return value.strip()


class StaticSvgVisual(BaseModel):
    """Accessible, sanitized SVG for explanations that do not need motion."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["static_svg"]
    svg_source: str = Field(min_length=1, max_length=12_000)
    alt_text: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=10, max_length=1000)

    @field_validator("svg_source")
    @classmethod
    def validate_svg(cls, value: str) -> str:
        return _validate_safe_svg(value, animated=False)


class AnimatedSvgVisual(BaseModel):
    """Animated SVG plus a static fallback for reduced-motion preferences."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["animated_svg"]
    svg_source: str = Field(min_length=1, max_length=12_000)
    reduced_motion_svg_source: str = Field(min_length=1, max_length=12_000)
    alt_text: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=10, max_length=1000)

    @field_validator("svg_source")
    @classmethod
    def validate_animated_svg(cls, value: str) -> str:
        return _validate_safe_svg(value, animated=True)

    @field_validator("reduced_motion_svg_source")
    @classmethod
    def validate_static_fallback(cls, value: str) -> str:
        return _validate_safe_svg(value, animated=False)


NoteVisual = Annotated[
    ReferenceImageVisual | StaticSvgVisual | AnimatedSvgVisual,
    Field(discriminator="type"),
]


class NotesSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=10, max_length=1500)
    example: str | None = Field(default=None, max_length=600)
    visuals: list[NoteVisual] = Field(default_factory=list, max_length=2)


class Notes(BaseModel):
    """What the AI returns for the notes step."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    sections: list[NotesSection] = Field(min_length=1, max_length=8)
    key_points: list[str] = Field(min_length=1, max_length=10)


class RemedialSection(NotesSection):
    purpose: Literal["misconception", "counter_example", "correct_idea"]


class RemedialNotes(BaseModel):
    """Focused notes for a weak topic: why the misunderstanding is wrong, a
    counter-example, the correct idea, and two check questions."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    sections: list[RemedialSection] = Field(min_length=3, max_length=4)
    check_questions: list[Question] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def _covers_every_purpose(self) -> "RemedialNotes":
        purposes = {section.purpose for section in self.sections}
        missing = {"misconception", "counter_example", "correct_idea"} - purposes
        if missing:
            raise ValueError("missing sections for: " + ", ".join(sorted(missing)))
        return self


class RemedialReviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    issues: list[str] = Field(default_factory=list, max_length=10)


# --- API models -----------------------------------------------------------


class TopicRef(BaseModel):
    slug: str
    title: str
    unit_title: str | None = None
    tracer_key: str | None = None


class LessonQuestionOut(Question):
    id: int


class ContentIds(BaseModel):
    notes: int | None = None
    lesson: int | None = None
    questions: int | None = None


class LessonOut(BaseModel):
    topic: TopicRef
    notes: Notes | None = None
    lesson: TraceLesson | None = None
    questions: list[LessonQuestionOut] = Field(default_factory=list)
    content_ids: ContentIds = Field(default_factory=ContentIds)
    status: dict[str, str] = Field(
        default_factory=dict, description="Status of notes, lesson and questions content"
    )
    generated_by: dict[str, str | None] = Field(default_factory=dict)


class RemedialOut(BaseModel):
    id: int
    topic_slug: str
    version: int
    status: str
    model_used: str | None = None
    created_at: datetime
    notes: RemedialNotes
