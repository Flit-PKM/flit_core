from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from exceptions import ValidationError
from models.relationship import RelationshipType
from models.user import User
from schemas.relationship import RelationshipCreate, RelationshipRead
from service.note import get_note_or_404
from service.relationship import (
    create_relationship,
    delete_relationship_for_user,
    filter_relationships_with_active_peers,
    get_relationship_or_404,
    list_relationships_for_note,
    update_relationship_type,
)

router = APIRouter(prefix="/v2/relationships", tags=["relationships-v2"])


class RelationshipUpdateV2(BaseModel):
    type: RelationshipType


@router.get("", response_model=List[RelationshipRead])
async def list_relationships_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    note_id: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
):
    if not note_id:
        raise ValidationError("note_id query parameter is required")
    await get_note_or_404(db, note_id, current_user.id)
    relationships = await list_relationships_for_note(
        db, note_id, skip=skip, limit=limit
    )
    return await filter_relationships_with_active_peers(
        db, note_id, current_user.id, relationships
    )


@router.post("", response_model=RelationshipRead, status_code=status.HTTP_201_CREATED)
async def create_relationship_v2(
    payload: RelationshipCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_relationship(db, payload, current_user.id)


@router.get("/{note_a_id}/{note_b_id}", response_model=RelationshipRead)
async def get_relationship_v2(
    note_a_id: str,
    note_b_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, note_a_id, current_user.id)
    await get_note_or_404(db, note_b_id, current_user.id)
    return await get_relationship_or_404(db, note_a_id, note_b_id)


@router.patch("/{note_a_id}/{note_b_id}", response_model=RelationshipRead)
async def update_relationship_v2(
    note_a_id: str,
    note_b_id: str,
    payload: RelationshipUpdateV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await update_relationship_type(
        db, note_a_id, note_b_id, payload.type, current_user.id
    )


@router.delete("/{note_a_id}/{note_b_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_relationship_v2(
    note_a_id: str,
    note_b_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_relationship_for_user(db, note_a_id, note_b_id, current_user.id)
    return None
