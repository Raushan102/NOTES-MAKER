"""POST /api/chat (streamed) and GET /api/chat/history."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.errors import AIError
from app.llm.reasons import log_fallback, reason_code
from app.models import STUDENT_ID, ChatMessage
from app.schemas.chat import ChatHistoryOut, ChatMessageOut, ChatRequest
from app.services import chat as chat_service
from app.services.limits import limiter
from app.sse import SSE_HEADERS, sse

logger = logging.getLogger("app.chat")

router = APIRouter()


def _pieces(text: str, size: int = 24) -> list[str]:
    """Split the offline reply into small pieces so it streams like a real answer."""
    return [text[index : index + size] for index in range(0, len(text), size)]


@router.post("/chat")
async def chat(payload: ChatRequest) -> StreamingResponse:
    """Stream Dost's reply as server-sent events: chat.token, then chat.done.

    When the AI is unavailable and USE_SEED_FALLBACK is on, a plain reply built
    from the current step is streamed instead and marked offline.
    """
    limiter.check_chat()
    with SessionLocal() as db:
        context = chat_service.build_context(db, payload.topic_slug, payload.step)
        history = chat_service.recent_history(db)
    chat_service.save_message("user", payload.message, payload.topic_slug, payload.step)

    async def events() -> AsyncIterator[str]:
        pieces: list[str] = []
        offline = False
        offline_reason: str | None = None
        try:
            async for piece in chat_service.stream_reply(context, history, payload.message):
                pieces.append(piece)
                yield sse("chat.token", {"token": piece})
        except AIError as exc:
            if not get_settings().use_seed_fallback:
                yield sse("chat.error", {"message": exc.message, "reason": reason_code(exc)})
                return
            log_fallback(logger, "chat reply", exc)
            offline = True
            offline_reason = reason_code(exc)
            for piece in _pieces(chat_service.offline_reply(context)):
                pieces.append(piece)
                yield sse("chat.token", {"token": piece})
        reply = "".join(pieces).strip()
        if not reply:
            yield sse("chat.error", {"message": "Dost had nothing to say. Please try again."})
            return
        message_id = chat_service.save_message(
            "assistant", reply, payload.topic_slug, payload.step
        )
        yield sse(
            "chat.done",
            {
                "message_id": message_id,
                "reply": reply,
                "offline": offline,
                "offline_reason": offline_reason,
            },
        )

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/chat/history", response_model=ChatHistoryOut)
def history(db: Session = Depends(get_db)) -> ChatHistoryOut:
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.student_id == STUDENT_ID)
        .order_by(ChatMessage.id.desc())
        .limit(20)
    ).all()
    return ChatHistoryOut(
        messages=[
            ChatMessageOut(
                id=row.id,
                role=row.role,
                text=row.text,
                topic_slug=row.topic_slug,
                step=row.step,
                created_at=row.created_at,
            )
            for row in reversed(rows)
        ]
    )
