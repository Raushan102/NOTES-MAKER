"""Dost chat: build the context, stream the reply, save both messages.

Dost only explains. It has no tools and never sees anything but the topic, the
current step, the weak topics and the recent conversation.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.errors import InvalidInputError
from app.llm import prompts, retry
from app.models import STUDENT_ID, ChatMessage, Topic, TopicPerformance
from app.services import content as content_service

HISTORY_FOR_MODEL = 10
HISTORY_FOR_CLIENT = 20


def build_context(db: Session, topic_slug: str | None, step: int | None) -> dict[str, Any]:
    """Everything Dost is told about the student's situation right now."""
    context: dict[str, Any] = {"topic_title": None, "step": None, "weak_topics": []}
    if topic_slug:
        topic = content_service.topic_by_slug(db, topic_slug)
        context["topic_title"] = topic.title
        lesson_row = content_service.current_content(db, topic.id, "lesson")
        if lesson_row and step is not None:
            steps = lesson_row.data["steps"]
            if step >= len(steps):
                raise InvalidInputError(
                    f"Step {step} does not exist: this lesson has {len(steps)} steps."
                )
            current = steps[step]
            context["step"] = {
                "number": step + 1,
                "total": len(steps),
                "fact": current["fact"],
                "narration": current.get("narration"),
                "vars": current.get("vars", {}),
            }
    weak = db.scalars(
        select(Topic.title)
        .join(TopicPerformance, TopicPerformance.topic_id == Topic.id)
        .where(
            TopicPerformance.student_id == STUDENT_ID,
            TopicPerformance.is_weak.is_(True),
        )
        .order_by(Topic.position)
    ).all()
    context["weak_topics"] = list(weak)
    return context


def recent_history(db: Session, limit: int = HISTORY_FOR_MODEL) -> list[dict[str, str]]:
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.student_id == STUDENT_ID)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    ).all()
    return [{"role": row.role, "text": row.text} for row in reversed(rows)]


def save_message(role: str, text: str, topic_slug: str | None, step: int | None) -> int:
    with SessionLocal() as db:
        message = ChatMessage(
            student_id=STUDENT_ID, role=role, text=text, topic_slug=topic_slug, step=step
        )
        db.add(message)
        db.commit()
        return message.id


async def stream_reply(
    context: dict[str, Any], history: list[dict[str, str]], message: str
) -> AsyncIterator[str]:
    """Yield Dost's reply piece by piece."""
    system_prompt = prompts.chat_system_prompt(context)
    user_content = prompts.chat_user_message(history, message)
    async for piece in retry.stream_chat("chat", system_prompt, user_content):
        yield piece


def offline_reply(context: dict[str, Any]) -> str:
    """A plain reply built from the current step, used when the AI is unavailable."""
    step = context.get("step")
    if not step:
        return (
            "Abhi Dost AI se connect nahi ho pa raha. Thodi der baad dobara message karke dekho."
        )
    narration = step.get("narration") or ""
    return (
        "Abhi Dost AI se connect nahi ho pa raha, par main is step ki baat kar sakta hoon. "
        f"Is step pe hota yeh hai: {step['fact']} {narration} "
        "Ek baar khud soch ke dekho, phir mujhse dobara poochho."
    ).strip()
