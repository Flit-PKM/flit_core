"""Sync v2: batch note and graph push with version checks."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError, ValidationError
from models.category import Category
from models.note import Note
from models.note_category import NoteCategory
from models.relationship import Relationship, RelationshipType
from schemas.category import CategoryCreate, CategoryUpdate
from schemas.note_category import NoteCategoryCreate
from schemas.relationship import RelationshipCreate
from service.category import create_category, delete_category, update_category
from service.note import create_note, get_note, update_note_body
from service.note_category import link_note_category, unlink_note_category
from service.relationship import (
    create_relationship,
    delete_relationship_for_user,
    update_relationship_type,
)


class SyncNotePushV2(BaseModel):
    id: str | None = Field(None, description="ULID; omit to create")
    version: int | None = None
    body: str = Field(..., min_length=1)


class SyncNotePushResultV2(BaseModel):
    id: str
    version: int
    status: str


class SyncCategoryPushV2(BaseModel):
    id: str | None = Field(None, description="ULID; omit to create")
    version: int | None = None
    name: str | None = Field(None, min_length=1)
    is_deleted: bool = False


class SyncCategoryPushResultV2(BaseModel):
    id: str
    version: int
    status: str


class SyncRelationshipPushV2(BaseModel):
    note_a_id: str
    note_b_id: str
    version: int | None = None
    type: RelationshipType | None = None
    is_deleted: bool = False


class SyncRelationshipPushResultV2(BaseModel):
    note_a_id: str
    note_b_id: str
    version: int
    status: str


class SyncNoteCategoryPushV2(BaseModel):
    note_id: str
    category_id: str
    version: int | None = None
    is_deleted: bool = False


class SyncNoteCategoryPushResultV2(BaseModel):
    note_id: str
    category_id: str
    version: int
    status: str


def _check_version(label: str, client: int | None, server: int) -> None:
    if client is not None and client != server:
        raise ConflictError(
            f"Version mismatch for {label}: client={client} server={server}"
        )


async def push_notes_v2(
    session: AsyncSession,
    *,
    user_id: int,
    notes: list[SyncNotePushV2],
    actor: str,
) -> list[SyncNotePushResultV2]:
    results: list[SyncNotePushResultV2] = []
    for item in notes:
        if not item.id:
            note = await create_note(
                session, user_id=user_id, body=item.body, actor=actor
            )
            results.append(
                SyncNotePushResultV2(id=note.id, version=note.version, status="created")
            )
            continue
        note = await get_note(session, item.id)
        if not note or note.user_id != user_id:
            raise NotFoundError(f"Note not found: {item.id}")
        _check_version(item.id, item.version, note.version)
        note = await update_note_body(
            session,
            item.id,
            body=item.body,
            actor=actor,
            base_version=item.version,
            user_id=user_id,
        )
        results.append(
            SyncNotePushResultV2(id=note.id, version=note.version, status="updated")
        )
    return results


async def pull_categories_v2(
    session: AsyncSession, user_id: int, *, skip: int, limit: int
) -> list[Category]:
    result = await session.execute(
        select(Category)
        .where(Category.user_id == user_id)
        .order_by(Category.id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def push_categories_v2(
    session: AsyncSession,
    *,
    user_id: int,
    categories: list[SyncCategoryPushV2],
) -> list[SyncCategoryPushResultV2]:
    results: list[SyncCategoryPushResultV2] = []
    for item in categories:
        if not item.id:
            if item.is_deleted:
                raise ValidationError("Cannot create a deleted category")
            if not item.name:
                raise ValidationError("Category name is required")
            category = await create_category(
                session, CategoryCreate(name=item.name), user_id
            )
            results.append(
                SyncCategoryPushResultV2(
                    id=category.id, version=category.version, status="created"
                )
            )
            continue

        result = await session.execute(
            select(Category).where(
                Category.id == item.id, Category.user_id == user_id
            )
        )
        category = result.scalar_one_or_none()
        if not category:
            raise NotFoundError(f"Category not found: {item.id}")
        _check_version(item.id, item.version, category.version)

        if item.is_deleted:
            if not category.is_deleted:
                await delete_category(session, category.id, user_id)
                await session.refresh(category)
            results.append(
                SyncCategoryPushResultV2(
                    id=category.id, version=category.version, status="deleted"
                )
            )
            continue

        if category.is_deleted:
            category.is_deleted = False
            category.version += 1
            await session.flush()
        if item.name and item.name != category.name:
            category = await update_category(
                session, category.id, CategoryUpdate(name=item.name), user_id
            )
        await session.refresh(category)
        results.append(
            SyncCategoryPushResultV2(
                id=category.id, version=category.version, status="updated"
            )
        )
    return results


async def _user_note_ids(session: AsyncSession, user_id: int) -> set[str]:
    result = await session.execute(select(Note.id).where(Note.user_id == user_id))
    return {row[0] for row in result.all()}


async def pull_relationships_v2(
    session: AsyncSession, user_id: int, *, skip: int, limit: int
) -> list[Relationship]:
    note_ids = await _user_note_ids(session, user_id)
    if not note_ids:
        return []
    result = await session.execute(
        select(Relationship)
        .where(
            Relationship.note_a_id.in_(note_ids),
            Relationship.note_b_id.in_(note_ids),
        )
        .order_by(Relationship.note_a_id, Relationship.note_b_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def _get_relationship_row(
    session: AsyncSession, note_a_id: str, note_b_id: str
) -> Relationship | None:
    return await session.get(Relationship, (note_a_id, note_b_id))


async def push_relationships_v2(
    session: AsyncSession,
    *,
    user_id: int,
    relationships: list[SyncRelationshipPushV2],
) -> list[SyncRelationshipPushResultV2]:
    results: list[SyncRelationshipPushResultV2] = []
    for item in relationships:
        existing = await _get_relationship_row(session, item.note_a_id, item.note_b_id)
        label = f"{item.note_a_id}:{item.note_b_id}"

        if existing is None:
            if item.is_deleted:
                raise NotFoundError(f"Relationship not found: {label}")
            if item.type is None:
                raise ValidationError("Relationship type is required")
            rel = await create_relationship(
                session,
                RelationshipCreate(
                    note_a_id=item.note_a_id,
                    note_b_id=item.note_b_id,
                    type=item.type,
                ),
                user_id,
            )
            results.append(
                SyncRelationshipPushResultV2(
                    note_a_id=rel.note_a_id,
                    note_b_id=rel.note_b_id,
                    version=rel.version,
                    status="created",
                )
            )
            continue

        note_a = await session.get(Note, item.note_a_id)
        note_b = await session.get(Note, item.note_b_id)
        if (
            note_a is None
            or note_b is None
            or note_a.user_id != user_id
            or note_b.user_id != user_id
        ):
            raise NotFoundError(f"Relationship not found: {label}")
        _check_version(label, item.version, existing.version)

        if item.is_deleted:
            if not existing.is_deleted:
                await delete_relationship_for_user(
                    session, item.note_a_id, item.note_b_id, user_id
                )
                await session.refresh(existing)
            results.append(
                SyncRelationshipPushResultV2(
                    note_a_id=existing.note_a_id,
                    note_b_id=existing.note_b_id,
                    version=existing.version,
                    status="deleted",
                )
            )
            continue

        if existing.is_deleted:
            if item.type is None:
                raise ValidationError("Relationship type is required")
            rel = await create_relationship(
                session,
                RelationshipCreate(
                    note_a_id=item.note_a_id,
                    note_b_id=item.note_b_id,
                    type=item.type,
                ),
                user_id,
            )
        elif item.type is not None and item.type != existing.type:
            rel = await update_relationship_type(
                session, item.note_a_id, item.note_b_id, item.type, user_id
            )
        else:
            rel = existing
        results.append(
            SyncRelationshipPushResultV2(
                note_a_id=rel.note_a_id,
                note_b_id=rel.note_b_id,
                version=rel.version,
                status="updated",
            )
        )
    return results


async def pull_note_categories_v2(
    session: AsyncSession, user_id: int, *, skip: int, limit: int
) -> list[NoteCategory]:
    note_ids = await _user_note_ids(session, user_id)
    if not note_ids:
        return []
    result = await session.execute(
        select(NoteCategory)
        .where(NoteCategory.note_id.in_(note_ids))
        .order_by(NoteCategory.note_id, NoteCategory.category_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def push_note_categories_v2(
    session: AsyncSession,
    *,
    user_id: int,
    links: list[SyncNoteCategoryPushV2],
) -> list[SyncNoteCategoryPushResultV2]:
    results: list[SyncNoteCategoryPushResultV2] = []
    for item in links:
        note = await session.get(Note, item.note_id)
        category = await session.get(Category, item.category_id)
        if (
            note is None
            or note.user_id != user_id
            or category is None
            or category.user_id != user_id
        ):
            raise NotFoundError(
                f"Note-category link not found: {item.note_id}:{item.category_id}"
            )
        existing = await session.get(NoteCategory, (item.note_id, item.category_id))
        label = f"{item.note_id}:{item.category_id}"

        if existing is None:
            if item.is_deleted:
                raise NotFoundError(f"Note-category link not found: {label}")
            if category.is_deleted:
                raise NotFoundError("Category not found")
            link = await link_note_category(
                session,
                NoteCategoryCreate(note_id=item.note_id, category_id=item.category_id),
                user_id,
            )
            results.append(
                SyncNoteCategoryPushResultV2(
                    note_id=link.note_id,
                    category_id=link.category_id,
                    version=link.version,
                    status="created",
                )
            )
            continue

        _check_version(label, item.version, existing.version)

        if item.is_deleted:
            if not existing.is_deleted:
                await unlink_note_category(session, item.note_id, item.category_id)
                await session.refresh(existing)
            results.append(
                SyncNoteCategoryPushResultV2(
                    note_id=existing.note_id,
                    category_id=existing.category_id,
                    version=existing.version,
                    status="deleted",
                )
            )
            continue

        if existing.is_deleted:
            link = await link_note_category(
                session,
                NoteCategoryCreate(note_id=item.note_id, category_id=item.category_id),
                user_id,
            )
        else:
            link = existing
        results.append(
            SyncNoteCategoryPushResultV2(
                note_id=link.note_id,
                category_id=link.category_id,
                version=link.version,
                status="updated",
            )
        )
    return results
