from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError, ConflictError
from logging_config import get_logger
from ids import new_id
from models.category import Category
from schemas.category import CategoryCreate, CategoryUpdate

logger = get_logger(__name__)


async def create_category(
    session: AsyncSession, data: CategoryCreate, user_id: int
) -> Category:
    """Create a new category for a user."""
    category_dict = data.model_dump()
    category_dict["user_id"] = user_id
    category_dict["id"] = new_id()
    db_category = Category(**category_dict)
    session.add(db_category)
    try:
        async with session.begin_nested():
            await session.flush()
            await session.refresh(db_category)
    except IntegrityError:
        raise ConflictError("Category with this name already exists for this user") from None
    logger.info("Category created: id=%s, name=%s, user_id=%s", db_category.id, db_category.name, user_id)
    return db_category


async def get_category(
    session: AsyncSession, category_id: str, user_id: Optional[int] = None
) -> Category | None:
    """Get an active (non-deleted) category by ID, optionally filtering by user_id."""
    query = select(Category).where(
        Category.id == category_id,
        Category.is_deleted == False,
    )
    if user_id is not None:
        query = query.where(Category.user_id == user_id)
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def get_category_or_404(
    session: AsyncSession, category_id: str, user_id: Optional[int] = None
) -> Category:
    """Get a category by ID or raise 404, optionally filtering by user_id for ownership verification."""
    category = await get_category(session, category_id, user_id)
    if not category:
        raise NotFoundError("Category not found")
    return category


async def get_all_categories(
    session: AsyncSession,
    user_id: int,
    *,
    skip: int = 0,
    limit: int = 100,
) -> List[Category]:
    """Get all active (non-deleted) categories for a specific user."""
    result = await session.execute(
        select(Category)
        .where(Category.user_id == user_id, Category.is_deleted == False)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def update_category(
    session: AsyncSession,
    category_id: str,
    data: CategoryUpdate,
    user_id: int,
) -> Category:
    """Update a category, verifying ownership first."""
    category = await get_category_or_404(session, category_id, user_id)
    payload = data.model_dump(exclude_unset=True)
    old_name = category.name
    for field, value in payload.items():
        setattr(category, field, value)
    try:
        async with session.begin_nested():
            await session.flush()
            await session.refresh(category)
    except IntegrityError:
        raise ConflictError("Category with this name already exists for this user") from None
    if category.name != old_name:
        category.version += 1
        from service.note_category import list_notes_for_category
        from service.note_markdown import parse_note_body
        from service.note_persistence import set_note_tags

        notes = await list_notes_for_category(session, category.id, skip=0, limit=10_000)
        for note in notes:
            try:
                tags = [
                    category.name if t == old_name else t
                    for t in parse_note_body(note.body).tags
                ]
            except Exception:
                tags = [category.name]
            if category.name not in tags:
                tags.append(category.name)
            await set_note_tags(session, note, tags)
        await session.flush()
        await session.refresh(category)
    logger.info("Category updated: id=%s, user_id=%s", category_id, user_id)
    return category


async def delete_category(
    session: AsyncSession, category_id: str, user_id: int
) -> None:
    """Soft-delete a category by id and user_id. Idempotent if already soft-deleted."""
    result = await session.execute(
        select(Category).where(
            Category.id == category_id,
            Category.user_id == user_id,
        )
    )
    category = result.scalar_one_or_none()
    if not category:
        raise NotFoundError("Category not found")
    from service.note_category import list_notes_for_category, unlink_note_category

    notes = await list_notes_for_category(session, category.id, skip=0, limit=10_000)
    for note in notes:
        try:
            await unlink_note_category(session, note.id, category.id)
        except NotFoundError:
            continue
    category.is_deleted = True
    category.version += 1
    await session.flush()
    logger.info("Category soft-deleted: id=%s, user_id=%s", category_id, user_id)
