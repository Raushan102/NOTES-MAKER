"""Authenticated MCP server for DOST's private Notes-Maker tools.

Run through the FastAPI mount at /mcp. Every tool call validates the Supabase
access token from the MCP HTTP Authorization header; no owner ID is accepted
from tool arguments. Writes are two-phase and require a user-held confirmation
code returned by propose_note_update.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import timedelta
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import SessionLocal
from app.models import UserNote, utcnow
from app.note_models import (
    NoteDostEditProposal,
    NoteSyllabusVersion,
    NoteTopic,
    NoteTopicContentVersion,
    NoteTopicPlacement,
)
from app.schemas.note_hierarchy import NoteContentUpdate
from app.services.note_generation_jobs import owner_session
from app.services.note_quiz_keys import split_quiz_content

mcp = FastMCP(
    "DOST Notes-Maker",
    instructions=(
        "Tools for searching and reading only the authenticated user's private "
        "study notes. Never propose or confirm an edit unless the user explicitly "
        "requested that change. A proposal is not saved until the user returns "
        "its confirmation code in a separate confirmation request."
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)

PROPOSAL_TTL = timedelta(minutes=10)


async def _authenticated_owner(ctx: Context) -> str:
    request = getattr(ctx.request_context, "request", None)
    headers = getattr(request, "headers", {}) if request is not None else {}
    authorization = headers.get("authorization") if headers else None
    user = await get_current_user(authorization=authorization)
    return user["id"]


def _note_or_404(db: Session, note_id: int, owner_id: str) -> UserNote:
    note = db.scalar(
        select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == owner_id)
    )
    if note is None:
        raise ValueError("Note not found.")
    return note


def _topic_or_404(db: Session, note_id: int, topic_id: int) -> NoteTopic:
    topic = db.scalar(
        select(NoteTopic).where(
            NoteTopic.id == topic_id,
            NoteTopic.note_id == note_id,
        )
    )
    if topic is None:
        raise ValueError("Topic not found in this note.")
    return topic


def search_notes_for_owner(owner_id: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search only notes owned by the verified caller."""
    term = query.strip()
    if not term:
        raise ValueError("Search query cannot be blank.")
    if len(term) > 160 or not 1 <= limit <= 20:
        raise ValueError("Search query or result limit is outside the allowed range.")
    with owner_session(owner_id) as db:
        rows = db.scalars(
            select(UserNote)
            .where(
                UserNote.owner_id == owner_id,
                or_(
                    UserNote.title.ilike(f"%{term}%"),
                    UserNote.note_data["metadata"]["subject"].as_string().ilike(f"%{term}%"),
                ),
            )
            .order_by(UserNote.updated_at.desc())
            .limit(limit)
        ).all()
        return [
            {
                "note_id": row.id,
                "title": row.title,
                "subject": (
                    (row.note_data or {}).get("metadata", {}).get("subject", row.title)
                    if isinstance(row.note_data, dict) else row.title
                ),
            }
            for row in rows
        ]


def read_topic_for_owner(owner_id: str, note_id: int, topic_id: int) -> dict[str, Any]:
    """Read one owned topic and expose only public quiz-safe content."""
    with owner_session(owner_id) as db:
        note = _note_or_404(db, note_id, owner_id)
        topic = _topic_or_404(db, note_id, topic_id)
        revision = db.scalar(
            select(NoteTopicContentVersion)
            .where(
                NoteTopicContentVersion.note_id == note_id,
                NoteTopicContentVersion.topic_id == topic_id,
                NoteTopicContentVersion.version == topic.content_version,
            )
        ) if topic.content_version else None
        syllabus = db.scalar(
            select(NoteSyllabusVersion)
            .where(
                NoteSyllabusVersion.note_id == note_id,
                NoteSyllabusVersion.parse_status == "completed",
            )
            .order_by(NoteSyllabusVersion.version.desc())
            .limit(1)
        )
        placed = syllabus is not None and db.scalar(
            select(NoteTopicPlacement.id).where(
                NoteTopicPlacement.note_id == note_id,
                NoteTopicPlacement.syllabus_version_id == syllabus.id,
                NoteTopicPlacement.topic_id == topic_id,
            ).limit(1)
        ) is not None
        if not placed or topic.generation_status == "archived":
            raise ValueError("This topic is not in the current syllabus.")
        return {
            "note_id": note.id,
            "note_title": note.title,
            "topic_id": topic.id,
            "topic_title": topic.title,
            "content_version": topic.content_version,
            "generation_status": topic.generation_status,
            "content": split_quiz_content(revision.content)[0] if revision else None,
        }


def propose_edit_for_owner(
    owner_id: str,
    note_id: int,
    topic_id: int,
    expected_version: int,
    content: dict[str, Any],
    change_summary: str,
) -> dict[str, Any]:
    """Persist a short-lived proposal; this function never edits topic content."""
    summary = change_summary.strip()
    if not summary:
        raise ValueError("A clear change summary is required.")
    payload = NoteContentUpdate.model_validate({
        "content": content,
        "expected_version": expected_version,
        "change_source": "dost",
        "change_summary": summary,
    })
    # Validate quiz structure and keep private answer-key handling in the same
    # trusted helper used by the ordinary topic-content save route.
    split_quiz_content(payload.content)
    code = secrets.token_urlsafe(18)
    proposal_id = str(uuid.uuid4())
    with owner_session(owner_id) as db:
        _note_or_404(db, note_id, owner_id)
        topic = _topic_or_404(db, note_id, topic_id)
        syllabus = db.scalar(
            select(NoteSyllabusVersion)
            .where(
                NoteSyllabusVersion.note_id == note_id,
                NoteSyllabusVersion.parse_status == "completed",
            )
            .order_by(NoteSyllabusVersion.version.desc())
            .limit(1)
        )
        placed = syllabus is not None and db.scalar(
            select(NoteTopicPlacement.id).where(
                NoteTopicPlacement.note_id == note_id,
                NoteTopicPlacement.syllabus_version_id == syllabus.id,
                NoteTopicPlacement.topic_id == topic_id,
            ).limit(1)
        ) is not None
        if not placed or topic.generation_status == "archived":
            raise ValueError("This topic is not in the current syllabus.")
        if topic.content_version != expected_version:
            raise ValueError(
                f"Topic version is now {topic.content_version}; read the latest content before proposing an edit."
            )
        db.add(NoteDostEditProposal(
            id=proposal_id,
            owner_id=owner_id,
            note_id=note_id,
            topic_id=topic_id,
            expected_version=expected_version,
            proposed_content=payload.content,
            change_summary=summary,
            confirmation_hash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
            status="pending",
            expires_at=utcnow() + PROPOSAL_TTL,
        ))
        db.commit()
    return {
        "proposal_id": proposal_id,
        "status": "pending_confirmation",
        "expires_in_seconds": int(PROPOSAL_TTL.total_seconds()),
        "confirmation_code": code,
        "expected_version": expected_version,
        "preview": payload.content,
        "change_summary": summary,
        "important": (
            "Nothing has been saved. Show this exact preview to the user. "
            "Only call confirm_note_update after the user explicitly approves "
            "and supplies this confirmation code."
        ),
    }


def confirm_edit_for_owner(owner_id: str, proposal_id: str, confirmation_code: str) -> dict[str, Any]:
    """Commit one proposal after matching its user-held confirmation secret."""
    from app.routes.note_hierarchy import save_topic_content

    with owner_session(owner_id) as db:
        proposal = db.scalar(
            select(NoteDostEditProposal)
            .where(
                NoteDostEditProposal.id == proposal_id,
                NoteDostEditProposal.owner_id == owner_id,
            )
            .with_for_update()
        )
        if proposal is None:
            raise ValueError("Edit proposal not found.")
        if proposal.status == "confirmed":
            return {
                "proposal_id": proposal.id,
                "status": "confirmed",
                "content_version": proposal.resulting_version,
                "idempotent_replay": True,
            }
        if proposal.status != "pending":
            raise ValueError(f"This proposal is {proposal.status} and cannot be confirmed.")
        if utcnow() >= proposal.expires_at:
            proposal.status = "expired"
            db.commit()
            raise ValueError("This proposal expired. Ask DOST to prepare a new preview.")
        supplied_hash = hashlib.sha256(confirmation_code.encode("utf-8")).hexdigest()
        if not secrets.compare_digest(supplied_hash, proposal.confirmation_hash):
            raise ValueError("Confirmation code is incorrect.")
        topic = _topic_or_404(db, proposal.note_id, proposal.topic_id)
        if topic.content_version != proposal.expected_version:
            proposal.status = "stale"
            db.commit()
            raise ValueError("The topic changed after this preview. Read the latest version and prepare a new proposal.")

        payload = NoteContentUpdate.model_validate({
            "content": proposal.proposed_content,
            "expected_version": proposal.expected_version,
            "change_source": "dost",
            "change_summary": proposal.change_summary,
        })
        result = save_topic_content(
            proposal.note_id,
            proposal.topic_id,
            payload,
            {"id": owner_id},
            db,
        )
        proposal.status = "confirmed"
        proposal.resulting_version = result["version"]
        proposal.confirmed_at = utcnow()
        db.commit()
        return {
            "proposal_id": proposal.id,
            "status": "confirmed",
            "content_version": result["version"],
            "change_summary": proposal.change_summary,
            "idempotent_replay": False,
        }


@mcp.tool()
async def search_notes(query: str, ctx: Context, limit: int = 10) -> list[dict[str, Any]]:
    """Search the authenticated user's own subject notes by title or subject."""
    owner_id = await _authenticated_owner(ctx)
    return search_notes_for_owner(owner_id, query, limit)


@mcp.tool()
async def get_topic_content(note_id: int, topic_id: int, ctx: Context) -> dict[str, Any]:
    """Read one topic from a note owned by the authenticated user."""
    owner_id = await _authenticated_owner(ctx)
    return read_topic_for_owner(owner_id, note_id, topic_id)


@mcp.tool()
async def propose_note_update(
    note_id: int,
    topic_id: int,
    expected_version: int,
    content: dict[str, Any],
    change_summary: str,
    ctx: Context,
) -> dict[str, Any]:
    """Prepare a preview only; never save. Returns a one-time code for user approval."""
    owner_id = await _authenticated_owner(ctx)
    return propose_edit_for_owner(
        owner_id, note_id, topic_id, expected_version, content, change_summary
    )


@mcp.tool()
async def confirm_note_update(
    proposal_id: str,
    confirmation_code: str,
    ctx: Context,
) -> dict[str, Any]:
    """Save a pending preview only when the user supplies its one-time confirmation code."""
    owner_id = await _authenticated_owner(ctx)
    return confirm_edit_for_owner(owner_id, proposal_id, confirmation_code)


def streamable_http_app():
    """Return the official MCP Streamable HTTP ASGI application."""
    return mcp.streamable_http_app()
