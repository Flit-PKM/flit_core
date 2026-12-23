from __future__ import annotations

from typing import List

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError, ConflictError
from ids import new_id
from logging_config import get_logger
from models.category import Category
from models.note import Note
from models.note_category import NoteCategory
from schemas.note_category import NoteCategoryCreate
from service.category import get_category
from service.note_validation import ensure_active_notes_for_user

logger = get_logger(__name__)


async def link_note_category(
    session: AsyncSession,
    data: NoteCategoryCreate,
    user_id: int,
) -> NoteCategory:
    await ensure_active_notes_for_user(session, [data.note_id], user_id)
    category = await get_category(session, data.category_id, user_id)
    if not category:
        raise NotFoundError("Category not found")
    existing = await session.get(NoteCategory, (data.note_id, data.category_id))
    if existing and not existing.is_deleted:
        raise ConflictError("Note already has this category")
    if existing:
        existing.is_deleted = False
        existing.version += 1
        link = existing
        await session.flush()
        await session.refresh(link)
    else:
        link = NoteCategory(note_id=data.note_id, category_id=data.category_id)
        session.add(link)
        try:
            async with session.begin_nested():
                await session.flush()
                await session.refresh(link)
        except IntegrityError:
            raise ConflictError("Note already has this category") from None
    note = await session.get(Note, data.note_id)
    if note:
        from service.note_persistence import set_note_tags

        parsed_tags = []
        try:
            from service.note_markdown import parse_note_body

            parsed_tags = list(parse_note_body(note.body).tags)
        except Exception:
            parsed_tags = []
        if category.name not in parsed_tags:
            parsed_tags.append(category.name)
            await set_note_tags(session, note, parsed_tags)
    logger.info("NoteCategory linked: note_id=%s, category_id=%s", data.note_id, data.category_id)
    return link


async def reconcile_tags_to_categories(
    session: AsyncSession,
    user_id: int,
    note_id: str,
    tags: list[str],
) -> None:
    """Create or revive categories named by frontmatter tags and link them to the note."""
    for raw in tags:
        name = raw.strip()
        if not name:
            continue
        result = await session.execute(
            select(Category).where(Category.user_id == user_id, Category.name == name)
        )
        category = result.scalar_one_or_none()
        if category is None:
            category = Category(id=new_id(), user_id=user_id, name=name)
            session.add(category)
            await session.flush()
        elif category.is_deleted:
            category.is_deleted = False
            category.version += 1
        link = await session.get(NoteCategory, (note_id, category.id))
        if link is None:
            session.add(NoteCategory(note_id=note_id, category_id=category.id))
        elif link.is_deleted:
            link.is_deleted = False
            link.version += 1
    await session.flush()


async def get_note_category(
    session: AsyncSession,
    note_id: str,
    category_id: str,
) -> NoteCategory | None:
    """Get an active (non-deleted) note-category link by note_id and category_id."""
    result = await session.execute(
        select(NoteCategory).where(
            NoteCategory.note_id == note_id,
            NoteCategory.category_id == category_id,
            NoteCategory.is_deleted == False,
        )
    )
    return result.scalar_one_or_none()


async def unlink_note_category(
    session: AsyncSession,
    note_id: str,
    category_id: str,
) -> None:
    """Soft-delete a note-category link. Idempotent if already soft-deleted."""
    result = await session.execute(
        select(NoteCategory).where(
            NoteCategory.note_id == note_id,
            NoteCategory.category_id == category_id,
        )
    )
    link = result.scalar_one_or_none()
    if not link:
        raise NotFoundError("Note-category link not found")
    link.is_deleted = True
    link.version += 1
    await session.flush()
    note = await session.get(Note, note_id)
    category = await session.get(Category, category_id)
    if note and category:
        from service.note_markdown import parse_note_body
        from service.note_persistence import set_note_tags

        try:
            tags = [t for t in parse_note_body(note.body).tags if t != category.name]
        except Exception:
            tags = []
        await set_note_tags(session, note, tags)
    logger.info(
        "NoteCategory soft-deleted (unlinked): note_id=%s, category_id=%s",
        note_id,
        category_id,
    )


async def list_categories_for_note(
    session: AsyncSession,
    note_id: str,
) -> List[Category]:
    """List active (non-deleted) categories for a note via active note-category links."""
    result = await session.execute(
        select(Category)
        .join(NoteCategory, NoteCategory.category_id == Category.id)
        .where(
            NoteCategory.note_id == note_id,
            NoteCategory.is_deleted == False,
            Category.is_deleted == False,
        )
    )
    return list(result.scalars().unique().all())


async def list_notes_for_category(
    session: AsyncSession,
    category_id: str,
    *,
    skip: int = 0,
    limit: int = 100,
) -> List[Note]:
    """List notes for a category via active note-category links."""
    result = await session.execute(
        select(Note)
        .join(NoteCategory, NoteCategory.note_id == Note.id)
        .where(
            NoteCategory.category_id == category_id,
            NoteCategory.is_deleted == False,
        )
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().unique().all())
