from __future__ import annotations

from typing import Any, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_sync_oauth_context, require_active_subscription_for_sync
from auth.dependencies import OAuthContext
from database.session import get_async_session
from service.events import list_events
from service.note import get_notes_by_user
from service.sync_v2 import SyncNotePushResultV2, SyncNotePushV2, push_notes_v2

router = APIRouter(
    prefix="/v2/sync",
    tags=["sync-v2"],
    dependencies=[Depends(require_active_subscription_for_sync)],
)


@router.post("/notes/push", response_model=List[SyncNotePushResultV2])
async def sync_push_notes_v2(
    body: List[SyncNotePushV2],
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
):
    actor = f"sync:{oauth.connected_app_id}"
    return await push_notes_v2(
        db, user_id=oauth.user_id, notes=body, actor=actor
    )


@router.get("/events")
async def sync_events_v2(
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
    since_seq: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    events = await list_events(
        db, user_id=oauth.user_id, since_seq=since_seq, limit=limit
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
        "next_seq": events[-1].seq if events else since_seq,
    }


@router.get("/notes")
async def sync_pull_notes_v2(
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, Any]:
    notes = await get_notes_by_user(
        db,
        oauth.user_id,
        skip=skip,
        limit=limit,
        include_archived=True,
    )
    return {
        "notes": [
            {
                "id": n.id,
                "version": n.version,
                "title": n.title,
                "body": n.body,
                "updated_at": n.updated_at.isoformat() if n.updated_at else None,
                "updated_by": n.updated_by,
            }
            for n in notes
        ]
    }