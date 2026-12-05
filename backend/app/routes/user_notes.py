"""Private user-owned JSON note CRUD endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user

from app.db import get_user_db
from app.models import UserNote
from app.schemas.user_notes import UserNoteCreate, UserNoteOut, UserNoteUpdate

router = APIRouter(prefix="/notes", tags=["user notes"])


@router.post("", response_model=UserNoteOut, status_code=status.HTTP_201_CREATED)
def create_note(
    payload: UserNoteCreate,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> UserNoteOut:
    note_data = dict(payload.note_data or {})
    metadata_value = note_data.get("metadata")
    metadata = dict(metadata_value) if isinstance(metadata_value, dict) else {}
    if payload.subject is not None:
        metadata["subject"] = payload.subject
    if payload.description is not None:
        metadata["description"] = payload.description
    if payload.language is not None:
        metadata["language"] = payload.language
    else:
        metadata.setdefault("language", "en")
    note_data["metadata"] = metadata
    stored_instructions = note_data.get("instructions")
    if payload.instructions is not None:
        note_data["instructions"] = payload.instructions
    else:
        note_data["instructions"] = (
            stored_instructions if isinstance(stored_instructions, dict) else {}
        )
    note_data.setdefault("schema_version", 1)
    row = UserNote(owner_id=user["id"], title=payload.title, note_data=note_data)
    db.add(row)
    db.flush()
    result = UserNoteOut(
        id=row.id, title=row.title, note_data=row.note_data,
        created_at=row.created_at, updated_at=row.updated_at,
    )
    db.commit()
    return result


@router.get("", response_model=list[UserNoteOut])
def list_notes(
    limit: int = Query(default=50, ge=1, le=100),
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> list[UserNoteOut]:
    rows = db.scalars(
        select(UserNote)
        .where(UserNote.owner_id == user["id"])
        .order_by(UserNote.updated_at.desc(), UserNote.id.desc())
        .limit(limit)
    ).all()
    return [UserNoteOut.model_validate(row) for row in rows]


@router.get("/{note_id}", response_model=UserNoteOut)
def get_note(
    note_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> UserNoteOut:
    row = db.scalar(
        select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == user["id"])
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    return UserNoteOut.model_validate(row)


@router.patch("/{note_id}", response_model=UserNoteOut)
def update_note(
    note_id: int,
    payload: UserNoteUpdate,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> UserNoteOut:
    row = db.scalar(
        select(UserNote)
        .where(UserNote.id == note_id, UserNote.owner_id == user["id"])
        .with_for_update()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Note not found.")

    updates = payload.model_dump(exclude_unset=True)
    if "title" in updates and updates["title"] is not None:
        row.title = updates["title"]

    note_data = dict(row.note_data or {})
    metadata_value = note_data.get("metadata")
    metadata = dict(metadata_value) if isinstance(metadata_value, dict) else {}
    for field in ("subject", "description", "language"):
        if field in updates:
            if updates[field] is None:
                metadata.pop(field, None)
            else:
                metadata[field] = updates[field]
    note_data["metadata"] = metadata
    if "instructions" in updates:
        if updates["instructions"] is None:
            note_data.pop("instructions", None)
        else:
            note_data["instructions"] = updates["instructions"]
    row.note_data = note_data
    db.commit()
    db.refresh(row)
    return UserNoteOut.model_validate(row)


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    note_id: int,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_user_db),
) -> Response:
    row = db.scalar(
        select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == user["id"])
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
