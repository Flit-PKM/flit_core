from __future__ import annotations

from datetime import datetime
from typing import List, Literal

from sqlalchemy import asc, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import NotFoundError
from logging_config import get_logger
from models.category import Category
from models.note import Note
from models.note_category import NoteCategory
from service.note_markdown import parse_note_body
from service.note_persistence import create_note_row, save_note_body
from service.notesearch import search_notes

logger = get_logger(__name__)

SortByField = Literal["updated_at", "created_at", "title"]
SortOrder = Literal["asc", "desc"]


def _status_excludes_archived(note: Note) -> bool:
    try:
        return parse_note_body(note.body).status != "archived"
    except Exception:
        return True


async def get_note(session: AsyncSession, note_id: str) -> Note | None:
    return await session.get(Note, note_id)


async def get_note_or_404(
    session: AsyncSession,
    note_id: str,
    user_id: int | None = None,
) -> Note:
    note = await get_note(session, note_id)
    if not note or (user_id is not None and note.user_id != user_id):
        raise NotFoundError("Note not found")
    return note


async def get_notes_by_ids(
    session: AsyncSession,
    user_id: int,
    note_ids: list[str],
) -> list[Note]:
    if not note_ids:
        return []
    unique_ids = list(dict.fromkeys(note_ids))
    stmt = select(Note).where(Note.id.in_(unique_ids), Note.user_id == user_id)
    result = await session.execute(stmt)
    notes = list(result.scalars().all())
    id_to_note = {n.id: n for n in notes}
    return [id_to_note[nid] for nid in note_ids if nid in id_to_note]


async def _category_names_for_notes(
    session: AsyncSession, note_ids: list[str]
) -> dict[str, set[str]]:
    if not note_ids:
        return {}
    result = await session.execute(
        select(NoteCategory.note_id, Category.name)
        .join(Category, Category.id == NoteCategory.category_id)
        .where(
            NoteCategory.note_id.in_(note_ids),
            NoteCategory.is_deleted == False,
            Category.is_deleted == False,
        )
    )
    names: dict[str, set[str]] = {nid: set() for nid in note_ids}
    for note_id, name in result.all():
        names.setdefault(note_id, set()).add(name)
    return names


def _note_matches_filters(
    note: Note,
    *,
    status: str | None,
    notebook: str | None,
    tags: list[str] | None,
    category_names: set[str],
    include_archived: bool,
) -> bool:
    parsed = parse_note_body(note.body)
    if not include_archived and parsed.status == "archived" and status != "archived":
        return False
    if status and parsed.status != status:
        return False
    if notebook and (parsed.notebook or "") != notebook:
        return False
    if tags:
        have = {t.lower() for t in parsed.tags} | {n.lower() for n in category_names}
        if any(tag.lower() not in have for tag in tags):
            return False
    return True


async def get_notes_by_user(
    session: AsyncSession,
    user_id: int,
    *,
    skip: int = 0,
    limit: int = 100,
    category_name: str | None = None,
    search: str | None = None,
    status: str | None = None,
    notebook: str | None = None,
    tags: list[str] | None = None,
    updated_after: datetime | None = None,
    updated_before: datetime | None = None,
    sort_by: SortByField = "updated_at",
    sort_order: SortOrder = "desc",
    include_archived: bool = False,
) -> List[Note]:
    # ponytail: status/notebook/tags live in markdown, so filter then page in Python.
    wanted_tags = [t.strip() for t in (tags or []) if t and t.strip()]
    if category_name and category_name not in wanted_tags:
        wanted_tags.append(category_name)

    if search:
        notes = await search_notes(
            session,
            user_id,
            search,
            skip=0,
            limit=10_000,
            updated_after=updated_after,
            updated_before=updated_before,
        )
    else:
        stmt = select(Note).where(Note.user_id == user_id)
        if updated_after is not None:
            stmt = stmt.where(Note.updated_at >= updated_after)
        if updated_before is not None:
            stmt = stmt.where(Note.updated_at <= updated_before)
        sort_col = {
            "updated_at": Note.updated_at,
            "created_at": Note.created_at,
            "title": Note.title,
        }[sort_by]
        direction = desc if sort_order == "desc" else asc
        stmt = stmt.order_by(direction(sort_col))
        result = await session.execute(stmt)
        notes = list(result.scalars().all())

    cat_names = await _category_names_for_notes(session, [n.id for n in notes])
    filtered = [
        n
        for n in notes
        if _note_matches_filters(
            n,
            status=status,
            notebook=notebook,
            tags=wanted_tags or None,
            category_names=cat_names.get(n.id, set()),
            include_archived=include_archived or status == "archived",
        )
    ]
    return filtered[skip : skip + limit]


async def create_note(
    session: AsyncSession,
    *,
    user_id: int,
    body: str,
    actor: str = "user",
    source_id: int | None = None,
) -> Note:
    note = await create_note_row(
        session, user_id=user_id, body=body, actor=actor, source_id=source_id
    )
    logger.info("Note created: id=%s, user_id=%s", note.id, user_id)
    return note


async def update_note_body(
    session: AsyncSession,
    note_id: str,
    *,
    body: str,
    actor: str,
    base_version: int | None = None,
    user_id: int | None = None,
) -> Note:
    note = await get_note_or_404(session, note_id, user_id)
    return await save_note_body(
        session,
        note,
        body=body,
        actor=actor,
        base_version=base_version,
    )