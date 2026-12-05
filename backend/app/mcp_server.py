"""Authenticated DOST MCP tools and a separate user-confirmation API."""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from mcp.server.fastmcp import Context, FastMCP
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.models import UserNote, utcnow
from app.note_models import NoteDostEditProposal, NoteSyllabusVersion, NoteTopic, NoteTopicContentVersion, NoteTopicPlacement
from app.schemas.note_hierarchy import NoteContentUpdate
from app.services.note_generation_jobs import owner_session
from app.services.note_quiz_keys import split_quiz_content

mcp = FastMCP(
    "DOST Notes-Maker",
    instructions=(
        "Search and read only the authenticated user's private notes. You may "
        "prepare an edit preview, but never claim it is saved. Saving requires "
        "the user's separate confirmation through the application UI."
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)
router = APIRouter(prefix="/notes", tags=["DOST edit proposals"])
PROPOSAL_TTL = timedelta(minutes=10)


class ConfirmDostProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]


async def _owner(ctx: Context) -> str:
    request = getattr(ctx.request_context, "request", None)
    headers = getattr(request, "headers", {}) if request is not None else {}
    user = await get_current_user(authorization=headers.get("authorization") if headers else None)
    return user["id"]


def _owned_note(db: Session, note_id: int, owner_id: str) -> UserNote:
    row = db.scalar(select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == owner_id))
    if row is None:
        raise ValueError("Note not found.")
    return row


def _owned_topic(db: Session, note_id: int, topic_id: int) -> NoteTopic:
    row = db.scalar(select(NoteTopic).where(NoteTopic.id == topic_id, NoteTopic.note_id == note_id))
    if row is None:
        raise ValueError("Topic not found in this note.")
    return row


def _current_syllabus_placement(db: Session, note_id: int, topic_id: int) -> bool:
    syllabus = db.scalar(
        select(NoteSyllabusVersion)
        .where(NoteSyllabusVersion.note_id == note_id, NoteSyllabusVersion.parse_status == "completed")
        .order_by(NoteSyllabusVersion.version.desc()).limit(1)
    )
    if syllabus is None:
        return False
    return db.scalar(
        select(NoteTopicPlacement.id).where(
            NoteTopicPlacement.note_id == note_id,
            NoteTopicPlacement.syllabus_version_id == syllabus.id,
            NoteTopicPlacement.topic_id == topic_id,
        ).limit(1)
    ) is not None


def search_notes_for_owner(owner_id: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
    term = query.strip()
    if not term or len(term) > 160 or not 1 <= limit <= 20:
        raise ValueError("Provide a search term and a result limit between 1 and 20.")
    with owner_session(owner_id) as db:
        rows = db.scalars(
            select(UserNote).where(
                UserNote.owner_id == owner_id,
                or_(
                    UserNote.title.ilike(f"%{term}%"),
                    UserNote.note_data["metadata"]["subject"].as_string().ilike(f"%{term}%"),
                ),
            ).order_by(UserNote.updated_at.desc()).limit(limit)
        ).all()
        return [
            {
                "note_id": row.id,
                "title": row.title,
                "subject": ((row.note_data or {}).get("metadata") or {}).get("subject", row.title),
            }
            for row in rows
        ]


def read_topic_for_owner(owner_id: str, note_id: int, topic_id: int) -> dict[str, Any]:
    with owner_session(owner_id) as db:
        note = _owned_note(db, note_id, owner_id)
        topic = _owned_topic(db, note_id, topic_id)
        if topic.generation_status == "archived" or not _current_syllabus_placement(db, note_id, topic_id):
            raise ValueError("This topic is not in the current syllabus.")
        revision = db.scalar(
            select(NoteTopicContentVersion).where(
                NoteTopicContentVersion.note_id == note_id,
                NoteTopicContentVersion.topic_id == topic_id,
                NoteTopicContentVersion.version == topic.content_version,
            )
        ) if topic.content_version else None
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
    owner_id: str, note_id: int, topic_id: int, expected_version: int,
    content: dict[str, Any], change_summary: str,
) -> dict[str, Any]:
    summary = change_summary.strip()
    if not summary:
        raise ValueError("A clear change summary is required.")
    payload = NoteContentUpdate.model_validate({
        "content": content,
        "expected_version": expected_version,
        "change_source": "dost",
        "change_summary": summary,
    })
    split_quiz_content(payload.content)
    proposal_id = str(uuid.uuid4())
    with owner_session(owner_id) as db:
        _owned_note(db, note_id, owner_id)
        topic = _owned_topic(db, note_id, topic_id)
        if topic.generation_status == "archived" or not _current_syllabus_placement(db, note_id, topic_id):
            raise ValueError("This topic is not in the current syllabus.")
        if topic.content_version != expected_version:
            raise ValueError(f"Topic version is now {topic.content_version}; read the latest content before proposing an edit.")
        db.add(NoteDostEditProposal(
            id=proposal_id, owner_id=owner_id, note_id=note_id, topic_id=topic_id,
            expected_version=expected_version, proposed_content=payload.content,
            change_summary=summary, status="pending", expires_at=utcnow() + PROPOSAL_TTL,
        ))
        db.commit()
    return {
        "proposal_id": proposal_id,
        "status": "pending_confirmation",
        "expires_in_seconds": int(PROPOSAL_TTL.total_seconds()),
        "expected_version": expected_version,
        "preview": payload.content,
        "change_summary": summary,
        "important": "Nothing has been saved. Show the exact preview. The user must approve it through the application's separate confirmation UI.",
    }


def confirm_edit_for_owner(owner_id: str, note_id: int, proposal_id: str) -> dict[str, Any]:
    from app.routes.note_hierarchy import save_topic_content

    with owner_session(owner_id) as db:
        proposal = db.scalar(
            select(NoteDostEditProposal).where(
                NoteDostEditProposal.id == proposal_id,
                NoteDostEditProposal.owner_id == owner_id,
                NoteDostEditProposal.note_id == note_id,
            ).with_for_update()
        )
        if proposal is None:
            raise ValueError("Edit proposal not found.")
        if proposal.status == "confirmed":
            return {
                "proposal_id": proposal.id, "status": "confirmed",
                "content_version": proposal.resulting_version, "idempotent_replay": True,
            }
        if proposal.status != "pending":
            raise ValueError(f"This proposal is {proposal.status} and cannot be confirmed.")
        if utcnow() >= proposal.expires_at:
            proposal.status = "expired"
            db.commit()
            raise ValueError("This proposal expired. Ask DOST to prepare a new preview.")
        topic = _owned_topic(db, note_id, proposal.topic_id)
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
        result = save_topic_content(note_id, proposal.topic_id, payload, {"id": owner_id}, db)
        proposal.status = "confirmed"
        proposal.resulting_version = result["version"]
        proposal.confirmed_at = utcnow()
        db.commit()
        return {
            "proposal_id": proposal.id, "status": "confirmed",
            "content_version": result["version"], "change_summary": proposal.change_summary,
            "idempotent_replay": False,
        }


@router.post("/{note_id}/edit-proposals/{proposal_id}/confirm")
def confirm_dost_note_update(
    note_id: int,
    proposal_id: str,
    payload: ConfirmDostProposalRequest,
    user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Called by the UI only after the user presses its explicit Confirm button."""
    try:
        return confirm_edit_for_owner(user["id"], note_id, proposal_id)
    except ValueError as exc:
        message = str(exc)
        raise HTTPException(status_code=404 if "not found" in message.lower() else 409, detail=message) from exc


@mcp.tool()
async def search_notes(query: str, ctx: Context, limit: int = 10) -> list[dict[str, Any]]:
    """Search the authenticated user's own notes by title or subject."""
    return search_notes_for_owner(await _owner(ctx), query, limit)


@mcp.tool()
async def get_topic_content(note_id: int, topic_id: int, ctx: Context) -> dict[str, Any]:
    """Read a topic in one of the authenticated user's notes without quiz answer keys."""
    return read_topic_for_owner(await _owner(ctx), note_id, topic_id)


@mcp.tool()
async def propose_note_update(
    note_id: int, topic_id: int, expected_version: int,
    content: dict[str, Any], change_summary: str, ctx: Context,
) -> dict[str, Any]:
    """Prepare an edit preview. Saving requires a separate user confirmation UI action."""
    return propose_edit_for_owner(
        await _owner(ctx), note_id, topic_id, expected_version, content, change_summary
    )


def streamable_http_app():
    """Return the official MCP Streamable HTTP ASGI application."""
    return mcp.streamable_http_app()
