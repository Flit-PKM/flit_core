from __future__ import annotations

from typing import Any, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_sync_oauth_context, require_active_subscription_for_sync
from auth.dependencies import OAuthContext
from database.session import get_async_session
from service.events import list_events
from service.note import get_notes_by_user
from service.sync_v2 import (
    SyncCategoryPushResultV2,
    SyncCategoryPushV2,
    SyncNoteCategoryPushResultV2,
    SyncNoteCategoryPushV2,
    SyncNotePushResultV2,
    SyncNotePushV2,
    SyncRelationshipPushResultV2,
    SyncRelationshipPushV2,
    pull_categories_v2,
    pull_note_categories_v2,
    pull_relationships_v2,
    push_categories_v2,
    push_note_categories_v2,
    push_notes_v2,
    push_relationships_v2,
)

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


@router.get("/categories")
async def sync_pull_categories_v2(
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, Any]:
    categories = await pull_categories_v2(
        db, oauth.user_id, skip=skip, limit=limit
    )
    return {
        "categories": [
            {
                "id": c.id,
                "name": c.name,
                "version": c.version,
                "is_deleted": c.is_deleted,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in categories
        ]
    }


@router.post("/categories/push", response_model=List[SyncCategoryPushResultV2])
async def sync_push_categories_v2(
    body: List[SyncCategoryPushV2],
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
):
    return await push_categories_v2(db, user_id=oauth.user_id, categories=body)


@router.get("/relationships")
async def sync_pull_relationships_v2(
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, Any]:
    relationships = await pull_relationships_v2(
        db, oauth.user_id, skip=skip, limit=limit
    )
    return {
        "relationships": [
            {
                "note_a_id": r.note_a_id,
                "note_b_id": r.note_b_id,
                "type": r.type.value if hasattr(r.type, "value") else r.type,
                "version": r.version,
                "is_deleted": r.is_deleted,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in relationships
        ]
    }


@router.post("/relationships/push", response_model=List[SyncRelationshipPushResultV2])
async def sync_push_relationships_v2(
    body: List[SyncRelationshipPushV2],
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
):
    return await push_relationships_v2(
        db, user_id=oauth.user_id, relationships=body
    )


@router.get("/note-categories")
async def sync_pull_note_categories_v2(
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, Any]:
    links = await pull_note_categories_v2(db, oauth.user_id, skip=skip, limit=limit)
    return {
        "note_categories": [
            {
                "note_id": link.note_id,
                "category_id": link.category_id,
                "version": link.version,
                "is_deleted": link.is_deleted,
                "updated_at": link.updated_at.isoformat() if link.updated_at else None,
            }
            for link in links
        ]
    }


@router.post("/note-categories/push", response_model=List[SyncNoteCategoryPushResultV2])
async def sync_push_note_categories_v2(
    body: List[SyncNoteCategoryPushV2],
    oauth: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
):
    return await push_note_categories_v2(db, user_id=oauth.user_id, links=body)
