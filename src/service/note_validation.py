from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError
from models.note import Note


async def ensure_active_notes_for_user(
    session: AsyncSession,
    note_ids: list[str],
    user_id: int,
) -> None:
    unique_ids = list(dict.fromkeys(note_ids))
    if not unique_ids:
        return
    result = await session.execute(
        select(Note.id).where(Note.id.in_(unique_ids), Note.user_id == user_id)
    )
    found = {row[0] for row in result.all()}
    for note_id in unique_ids:
        if note_id not in found:
            raise NotFoundError(f"Note not found: id={note_id}")