from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from service.events import list_events

router = APIRouter(prefix="/v2/events", tags=["events-v2"])


@router.get("")
async def list_events_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    since: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    events = await list_events(
        db, user_id=current_user.id, since_seq=since, limit=limit
    )
    return {
        "events": [
            {
                "seq": e.seq,
                "ts": e.ts.isoformat(),
                "actor": e.actor,
                "type": e.type,
                "note_id": e.note_id,
                "proposal_id": e.proposal_id,
                "comment_id": e.comment_id,
                "summary": e.summary,
            }
            for e in events
        ],
        "next_seq": events[-1].seq if events else since,
    }