from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.category import CategoryCreate, CategoryRead, CategoryUpdate
from service.category import (
    create_category,
    delete_category,
    get_all_categories,
    get_category_or_404,
    update_category,
)
from service.note_category import list_notes_for_category

router = APIRouter(prefix="/v2/categories", tags=["categories-v2"])


@router.get("", response_model=List[CategoryRead])
async def list_categories_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
):
    return await get_all_categories(db, current_user.id, skip=skip, limit=limit)


@router.post("", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
async def create_category_v2(
    payload: CategoryCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_category(db, payload, current_user.id)


@router.get("/{category_id}", response_model=CategoryRead)
async def get_category_v2(
    category_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await get_category_or_404(db, category_id, current_user.id)


@router.patch("/{category_id}", response_model=CategoryRead)
@router.put("/{category_id}", response_model=CategoryRead)
async def update_category_v2(
    category_id: str,
    payload: CategoryUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await update_category(db, category_id, payload, current_user.id)


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_category_v2(
    category_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    await delete_category(db, category_id, current_user.id)
    return None


@router.get("/{category_id}/notes")
async def list_category_notes_v2(
    category_id: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
):
    await get_category_or_404(db, category_id, current_user.id)
    notes = await list_notes_for_category(db, category_id, skip=skip, limit=limit)
    return {
        "notes": [
            {"id": n.id, "title": n.title, "version": n.version}
            for n in notes
            if n.user_id == current_user.id
        ]
    }
