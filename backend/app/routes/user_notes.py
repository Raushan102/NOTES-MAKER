"""Private user-owned JSON note CRUD endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_user_db
from app.models import UserNote
from app.schemas.user_notes import UserNoteCreate, UserNoteOut

router = APIRouter(prefix="/notes", tags=["user notes"])


@router.post("", response_model=UserNoteOut, status_code=status.HTTP_201_CREATED)
def create_note(
    payload: UserNoteCreate,
    user: dict = Depends(__import__("app.auth", fromlist=["get_current_user"]).get_current_user),
    db: Session = Depends(get_user_db),
) -> UserNoteOut:
    row = UserNote(owner_id=user["id"], title=payload.title, note_data=payload.note_data)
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
    user: dict = Depends(__import__("app.auth", fromlist=["get_current_user"]).get_current_user),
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
    user: dict = Depends(__import__("app.auth", fromlist=["get_current_user"]).get_current_user),
    db: Session = Depends(get_user_db),
) -> UserNoteOut:
    row = db.scalar(
        select(UserNote).where(UserNote.id == note_id, UserNote.owner_id == user["id"])
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Note not found.")
    return UserNoteOut.model_validate(row)


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    note_id: int,
    user: dict = Depends(__import__("app.auth", fromlist=["get_current_user"]).get_current_user),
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
