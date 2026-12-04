"""Schemas for syllabus extraction, topics, jobs and performance."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.notes import LessonOut


# --- What the AI returns for a pasted syllabus ----------------------------


class ExtractedTopic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    prerequisites: list[str] = Field(default_factory=list, max_length=6)


class ExtractedUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    topics: list[ExtractedTopic] = Field(min_length=1, max_length=30)


class TopicList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units: list[ExtractedUnit] = Field(min_length=1, max_length=20)


# --- API models -----------------------------------------------------------


class SyllabusRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    deadline: date | None = None
    hours_per_week: float | None = Field(default=None, gt=0, le=80)


class SyllabusTopicOut(BaseModel):
    slug: str
    title: str
    unit_title: str | None = None
    position: int
    prerequisites: list[str] = Field(default_factory=list)
    tracer_key: str | None = None
    planned_date: date | None = None
    active: bool = True


class SyllabusUnitOut(BaseModel):
    title: str
    topics: list[SyllabusTopicOut]


class SyllabusResponse(BaseModel):
    syllabus_id: int | None = None
    source: Literal["ai", "fallback"]
    deadline: date | None = None
    hours_per_week: float | None = None
    units: list[SyllabusUnitOut]
    topics: list[SyllabusTopicOut]
    message: str | None = None
    reason: str | None = Field(
        default=None, description="Why the known topics were used instead of the AI"
    )


class TopicProgress(BaseModel):
    answers: int = 0
    score: float | None = None
    is_weak: bool = False
    is_mastered: bool = False
    level: Literal["new", "learning", "weak", "mastered"] = "new"


class ContentSummary(BaseModel):
    notes: str | None = None
    lesson: str | None = None
    questions: str | None = None
    remedial: str | None = None


class TopicOut(BaseModel):
    id: int
    slug: str
    title: str
    unit_title: str | None = None
    position: int
    prerequisites: list[str] = Field(default_factory=list)
    tracer_key: str | None = None
    planned_date: date | None = None
    active: bool = True
    progress: TopicProgress
    content: ContentSummary


class GenerateRequest(BaseModel):
    force: bool = False


class GenerateResponse(BaseModel):
    topic_slug: str
    job_id: int | None = None
    status: str
    message: str
    content: LessonOut | None = None


class JobResult(BaseModel):
    message: str | None = Field(
        default=None, description="Short reason code, for example rate_limited"
    )
    detail: str | None = Field(default=None, description="Plain sentence about the result")


class JobOut(BaseModel):
    id: int
    type: str
    status: str
    stage: str | None = None
    progress: int = 0
    result_ref: str | None = None
    error: str | None = None
    result: JobResult = Field(default_factory=JobResult)
    created_at: datetime


class TopicPerformanceOut(BaseModel):
    slug: str
    title: str
    answers: int
    score: float
    is_weak: bool
    is_mastered: bool
    active: bool = True


class PerformanceOut(BaseModel):
    topics: list[TopicPerformanceOut]
    weak_topics: list[str]
    mastered_topics: list[str]


class ContentReportRequest(BaseModel):
    comment: str = Field(min_length=3, max_length=2000)


class ContentReportOut(BaseModel):
    id: int
    content_id: int
    created_at: datetime


class ContentOut(BaseModel):
    id: int
    topic_slug: str
    kind: str
    version: int
    status: str
    model_used: str | None = None
    created_at: datetime
    data: dict
