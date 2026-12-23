"""Sync v2: batch note push with version checks."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError
from service.note import create_note, get_note, update_note_body


class SyncNotePushV2(BaseModel):
    id: str | None = Field(None, description="ULID; omit to create")
    version: int | None = None
    body: str = Field(..., min_length=1)


class SyncNotePushResultV2(BaseModel):
    id: str
    version: int
    status: str


async def push_notes_v2(
    session: AsyncSession,
    *,
    user_id: int,
    notes: list[SyncNotePushV2],
    actor: str,
) -> list[SyncNotePushResultV2]:
    results: list[SyncNotePushResultV2] = []
    for item in notes:
        if not item.id:
            note = await create_note(
                session, user_id=user_id, body=item.body, actor=actor
            )
            results.append(
                SyncNotePushResultV2(id=note.id, version=note.version, status="created")
            )
            continue
        note = await get_note(session, item.id)
        if not note or note.user_id != user_id:
            raise NotFoundError(f"Note not found: {item.id}")
        if item.version is not None and item.version != note.version:
            raise ConflictError(
                f"Version mismatch for {item.id}: client={item.version} server={note.version}"
            )
        note = await update_note_body(
            session,
            item.id,
            body=item.body,
            actor=actor,
            base_version=item.version,
            user_id=user_id,
        )
        results.append(
            SyncNotePushResultV2(id=note.id, version=note.version, status="updated")
        )
    return results