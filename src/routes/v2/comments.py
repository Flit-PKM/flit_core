from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from database.session import get_async_session
from models.user import User
from schemas.v2.comment import CommentCreateV2, CommentReadV2, CommentUpdateV2
from service.comment import (
    create_comment,
    get_comment_for_user,
    list_comments,
    update_comment,
)

router = APIRouter(prefix="/v2/comments", tags=["comments-v2"])


@router.get("", response_model=List[CommentReadV2])
async def list_comments_v2(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
    note_id: str | None = Query(None),
    resolved: bool | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    return await list_comments(
        db,
        user_id=current_user.id,
        note_id=note_id,
        resolved=resolved,
        limit=limit,
    )


@router.post("", response_model=CommentReadV2, status_code=201)
async def create_comment_v2(
    payload: CommentCreateV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    return await create_comment(
        db,
        user_id=current_user.id,
        note_id=payload.note_id,
        body=payload.body,
        author="user",
        anchor=payload.anchor,
        reply_to=payload.reply_to,
    )


@router.patch("/{comment_id}", response_model=CommentReadV2)
async def patch_comment_v2(
    comment_id: str,
    payload: CommentUpdateV2,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    comment = await get_comment_for_user(db, comment_id, current_user.id)
    return await update_comment(
        db,
        comment,
        actor="user",
        body=payload.body,
        resolved=payload.resolved,
    )
