from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.note_category import NoteCategoryCreate, NoteCategoryRead
from service.category import get_category_or_404
from service.note import get_note_or_404
from service.note_category import (
    link_note_category,
    list_categories_for_note,
    unlink_note_category,
)

router = APIRouter(prefix="/v2/note-categories", tags=["note-categories-v2"])


@router.post("", response_model=NoteCategoryRead, status_code=status.HTTP_201_CREATED)
async def attach_category_v2(
    payload: NoteCategoryCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, payload.note_id, current_user.id)
    await get_category_or_404(db, payload.category_id, current_user.id)
    return await link_note_category(db, payload, current_user.id)


@router.delete("/{note_id}/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def detach_category_v2(
    note_id: str,
    category_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await get_note_or_404(db, note_id, current_user.id)
    await get_category_or_404(db, category_id, current_user.id)
    await unlink_note_category(db, note_id, category_id)
    return None
