"""Topics, generation, lessons, remedial notes and content reports."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import NotFoundError
from app.models import STUDENT_ID, Content, MistakeReport, Topic, TopicPerformance
from app.schemas.notes import LessonOut, RemedialOut
from app.schemas.topics import (
    ContentOut,
    ContentReportOut,
    ContentReportRequest,
    GenerateRequest,
    GenerateResponse,
    TopicOut,
    TopicProgress,
)
from app.services import content as content_service
from app.services import jobs, learning

router = APIRouter()


def _topic_out(db: Session, topic: Topic) -> TopicOut:
    performance = db.get(TopicPerformance, (STUDENT_ID, topic.id))
    answers = performance.answers if performance else 0
    score = performance.score if performance else 0.0
    return TopicOut(
        id=topic.id,
        slug=topic.slug,
        title=topic.title,
        unit_title=topic.unit_title,
        position=topic.position,
        prerequisites=list(topic.prerequisites or []),
        tracer_key=topic.tracer_key,
        planned_date=topic.planned_date,
        active=topic.active,
        progress=TopicProgress(
            answers=answers,
            score=round(score, 4) if answers else None,
            is_weak=bool(performance and performance.is_weak),
            is_mastered=learning.is_mastered(answers, score),
            level=learning.level(answers, score),
        ),
        content=content_service.content_summary(db, topic.id),
    )


@router.get("/topics", response_model=list[TopicOut])
def list_topics(
    include_inactive: bool = False, db: Session = Depends(get_db)
) -> list[TopicOut]:
    """The topics of the newest syllabus. With include_inactive, every topic ever seen."""
    query = select(Topic).order_by(Topic.position, Topic.id)
    if not include_inactive:
        query = query.where(Topic.active.is_(True))
    topics = db.scalars(query).all()
    return [_topic_out(db, topic) for topic in topics]


@router.get("/topics/{slug}", response_model=TopicOut)
def get_topic(slug: str, db: Session = Depends(get_db)) -> TopicOut:
    return _topic_out(db, content_service.topic_by_slug(db, slug))


@router.post("/topics/{slug}/generate", response_model=GenerateResponse)
async def generate_topic(
    slug: str,
    response: Response,
    payload: GenerateRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> GenerateResponse:
    """Start the content graph as a background job.

    Without force, a topic that already has approved content is returned as
    it is and no AI call is made.
    """
    topic = content_service.topic_by_slug(db, slug)
    force = bool(payload and payload.force)
    if not force and content_service.is_fully_approved(db, topic):
        response.status_code = 200
        return GenerateResponse(
            topic_slug=slug,
            job_id=None,
            status="done",
            message="Approved content already exists. Send force=true to generate it again.",
            content=content_service.lesson_payload(db, topic),
        )
    job = jobs.start_content_job(slug)
    response.status_code = 202
    return GenerateResponse(
        topic_slug=slug,
        job_id=job.id,
        status=job.status,
        message="Generation started. Follow it with GET /api/jobs/{job_id}/events.",
    )


@router.get("/topics/{slug}/lesson", response_model=LessonOut)
def get_lesson(slug: str, db: Session = Depends(get_db)) -> LessonOut:
    topic = content_service.topic_by_slug(db, slug)
    payload = content_service.lesson_payload(db, topic)
    if payload.notes is None and payload.lesson is None and not payload.questions:
        raise NotFoundError(
            f"Topic '{slug}' has no generated content yet. "
            f"Call POST /api/topics/{slug}/generate first."
        )
    return payload


@router.get("/topics/{slug}/remedial", response_model=RemedialOut)
def get_remedial(slug: str, db: Session = Depends(get_db)) -> RemedialOut:
    topic = content_service.topic_by_slug(db, slug)
    payload = content_service.remedial_payload(db, topic)
    if payload is None:
        raise NotFoundError(f"Topic '{slug}' has no remedial notes yet.")
    return payload


@router.post("/content/{content_id}/report", response_model=ContentReportOut, status_code=201)
def report_mistake(
    content_id: int, payload: ContentReportRequest, db: Session = Depends(get_db)
) -> ContentReportOut:
    if db.get(Content, content_id) is None:
        raise NotFoundError(f"No content with id {content_id}.")
    report = MistakeReport(content_id=content_id, comment=payload.comment)
    db.add(report)
    db.commit()
    db.refresh(report)
    return ContentReportOut(id=report.id, content_id=content_id, created_at=report.created_at)


@router.post("/content/{content_id}/revert", response_model=ContentOut)
def revert_content(content_id: int, db: Session = Depends(get_db)) -> ContentOut:
    row = content_service.revert_content(db, content_id)
    topic = db.get(Topic, row.topic_id)
    return ContentOut(
        id=row.id,
        topic_slug=topic.slug if topic else "",
        kind=row.kind,
        version=row.version,
        status=row.status,
        model_used=row.model_used,
        created_at=row.created_at,
        data=row.data,
    )
