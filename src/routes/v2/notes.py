from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.v2.note import NoteCreateV2, NoteListItemV2, NoteReadV2, NoteUpdateV2
from service.diff import make_unified_diff
from service.note import create_note, get_note_or_404, get_notes_by_user, update_note_body
from service.note_markdown import parse_note_body
from service.note_persistence import get_version_body, list_note_versions, undo_note
from service.note_category import list_categories_for_note
from service.proposal import list_proposals
from service.relationship import (
    filter_relationships_with_active_peers,
    list_relationships_for_note,
)
from schemas.category import CategoryRead
from schemas.relationship import RelationshipRead

router = APIRouter(prefix="/v2/notes", tags=["notes-v2"])


def _snippet(body: str, limit: int = 300) -> str:
    p = parse_note_body(body)
    text = f"{p.markdown_body}".strip()
    return text[:limit] + ("…" if len(text) > limit else "")


@router.get("", response_model=List[NoteListItemV2])
async def list_notes_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    search: str | None = Query(None),
    status: str | None = Query(None),
    notebook: str | None = Query(None),
    tags: list[str] | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    notes = await get_notes_by_user(
        db,
        current_user.id,
        skip=skip,
        limit=limit,
        search=search.strip() if search else None,
        status=status,
        notebook=notebook,
        tags=tags,
    )
    return [
        NoteListItemV2(
            id=n.id,
            title=n.title,
            snippet=_snippet(n.body),
            version=n.version,
            status=parse_note_body(n.body).status,
            updated_at=n.updated_at,
        )
        for n in notes
    ]


@router.post("", response_model=NoteReadV2, status_code=201)
async def create_note_v2(
    body: NoteCreateV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    note = await create_note(db, user_id=current_user.id, body=body.body, actor="user")
    return NoteReadV2.model_validate(note)


@router.get("/{note_id}/proposals")
async def list_note_proposals_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    state: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    await get_note_or_404(db, note_id, current_user.id)
    props = await list_proposals(
        db, user_id=current_user.id, state=state, note_id=note_id, limit=limit
    )
    return {
        "proposals": [
            {
                "id": p.id,
                "note_id": p.note_id,
                "reason": p.reason,
                "state": p.state,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in props
        ]
    }


@router.get("/{note_id}/versions")
async def list_note_versions_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, note_id, current_user.id)
    rows = await list_note_versions(db, note_id)
    return {
        "versions": [
            {
                "version": row.version,
                "actor": row.actor,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/{note_id}/versions/{version}/diff")
async def note_version_diff_v2(
    note_id: str,
    version: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    against: int | None = Query(None),
):
    await get_note_or_404(db, note_id, current_user.id)
    body = await get_version_body(db, note_id, version)
    if body is None:
        from exceptions import NotFoundError

        raise NotFoundError("Version not found")
    other_version = against if against is not None else version - 1
    other = ""
    if other_version >= 1:
        other_body = await get_version_body(db, note_id, other_version)
        if other_body is None:
            from exceptions import NotFoundError

            raise NotFoundError("Against version not found")
        other = other_body
    return {
        "note_id": note_id,
        "version": version,
        "against": other_version if other_version >= 1 else None,
        "unified_diff": make_unified_diff(other, body),
        "body": body,
        "against_body": other,
    }


@router.get("/{note_id}/categories", response_model=list[CategoryRead])
async def list_note_categories_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, note_id, current_user.id)
    cats = await list_categories_for_note(db, note_id)
    return [c for c in cats if c.user_id == current_user.id]


@router.get("/{note_id}/relationships", response_model=list[RelationshipRead])
async def list_note_relationships_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, note_id, current_user.id)
    rels = await list_relationships_for_note(db, note_id, skip=0, limit=1000)
    return await filter_relationships_with_active_peers(
        db, note_id, current_user.id, rels
    )


@router.get("/{note_id}", response_model=NoteReadV2)
async def get_note_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    note = await get_note_or_404(db, note_id, current_user.id)
    return NoteReadV2.model_validate(note)


@router.patch("/{note_id}", response_model=NoteReadV2)
async def patch_note_v2(
    note_id: str,
    payload: NoteUpdateV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    note = await update_note_body(
        db,
        note_id,
        body=payload.body,
        actor="user",
        base_version=payload.base_version,
        user_id=current_user.id,
    )
    return NoteReadV2.model_validate(note)


@router.post("/{note_id}/undo", response_model=NoteReadV2)
async def undo_note_v2(
    note_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    note = await get_note_or_404(db, note_id, current_user.id)
    note = await undo_note(db, note, actor="user")
    return NoteReadV2.model_validate(note)