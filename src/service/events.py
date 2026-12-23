"""Append-only event log."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.event import Event


async def append_event(
    session: AsyncSession,
    *,
    user_id: int,
    actor: str,
    type: str,
    note_id: str | None = None,
    proposal_id: str | None = None,
    comment_id: str | None = None,
    summary: dict[str, Any] | None = None,
) -> Event:
    row = Event(
        user_id=user_id,
        actor=actor,
        type=type,
        note_id=note_id,
        proposal_id=proposal_id,
        comment_id=comment_id,
        summary=summary,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row


async def list_events(
    session: AsyncSession,
    *,
    user_id: int,
    since_seq: int = 0,
    types: list[str] | None = None,
    limit: int = 50,
) -> list[Event]:
    stmt = (
        select(Event)
        .where(Event.user_id == user_id, Event.seq > since_seq)
        .order_by(Event.seq.asc())
        .limit(min(max(limit, 1), 200))
    )
    if types:
        stmt = stmt.where(Event.type.in_(types))
    result = await session.execute(stmt)
    return list(result.scalars().all())