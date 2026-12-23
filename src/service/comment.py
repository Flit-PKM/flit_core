"""Comment threads for notes."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError, ValidationError
from ids import new_id
from models.comment import Comment
from service.events import append_event
from service.note import get_note_or_404


async def list_comments(
    session: AsyncSession,
    *,
    user_id: int,
    note_id: str | None = None,
    resolved: bool | None = None,
    limit: int = 50,
) -> list[Comment]:
    stmt = select(Comment).where(Comment.user_id == user_id)
    if note_id:
        stmt = stmt.where(Comment.note_id == note_id)
    if resolved is not None:
        stmt = stmt.where(Comment.resolved == resolved)
    stmt = stmt.order_by(Comment.created_at.asc()).limit(min(max(limit, 1), 200))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_comment_for_user(
    session: AsyncSession, comment_id: str, user_id: int
) -> Comment:
    row = await session.get(Comment, comment_id)
    if not row or row.user_id != user_id:
        raise NotFoundError("Comment not found")
    return row


async def create_comment(
    session: AsyncSession,
    *,
    user_id: int,
    note_id: str,
    body: str,
    author: str,
    anchor: dict | None = None,
    reply_to: str | None = None,
) -> Comment:
    if not body.strip():
        raise ValidationError("Comment body is required")
    await get_note_or_404(session, note_id, user_id)
    thread_id = reply_to
    if reply_to:
        parent = await get_comment_for_user(session, reply_to, user_id)
        thread_id = parent.thread_id or parent.id
    row = Comment(
        id=new_id(),
        user_id=user_id,
        note_id=note_id,
        anchor=anchor,
        body=body,
        author=author,
        thread_id=thread_id,
    )
    session.add(row)
    await session.flush()
    await append_event(
        session,
        user_id=user_id,
        actor=author,
        type="comment.created",
        note_id=note_id,
        comment_id=row.id,
        summary={},
    )
    return row


async def update_comment(
    session: AsyncSession,
    comment: Comment,
    *,
    actor: str,
    body: str | None = None,
    resolved: bool | None = None,
) -> Comment:
    if body is not None:
        if not body.strip():
            raise ValidationError("Comment body is required")
        comment.body = body
    if resolved is not None:
        comment.resolved = resolved
    await session.flush()
    await append_event(
        session,
        user_id=comment.user_id,
        actor=actor,
        type="comment.updated",
        note_id=comment.note_id,
        comment_id=comment.id,
        summary={"resolved": comment.resolved},
    )
    return comment
