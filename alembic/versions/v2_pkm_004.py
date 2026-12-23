"""v2 PKM schema — preserve notes/graph while rewriting integer IDs to ULIDs.

Revision ID: v2_pkm_004
Revises: add_email_templates_003
Create Date: 2026-12-23

Reads live v1 integer PKM tables. Does not re-run baseline and does not wipe
users, billing, connected apps, or other non-PKM tables.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

import models  # noqa: F401
from ids import new_id
from models.base import Base
from service.note_markdown import compose_note_body, extract_search_text
from service.notesearch import normalize_for_search

revision: str = "v2_pkm_004"
down_revision: Union[str, Sequence[str], None] = "add_email_templates_003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PKM_TABLES = {
    "notes",
    "note_versions",
    "proposals",
    "comments",
    "events",
    "categories",
    "note_categories",
    "relationships",
    "notesearch",
}
_V1_DROP_ORDER = (
    "note_categories",
    "relationships",
    "notesearch",
    "notes",
    "categories",
    "proposals",
    "comments",
    "events",
    "note_versions",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "notes" not in tables:
        _create_v2_tables(bind)
        return

    note_cols = {col["name"] for col in inspector.get_columns("notes")}
    if "content" in note_cols:
        _migrate_v1_pkm(bind, tables)
        return
    if "body" in note_cols:
        _create_v2_tables(bind)
        return
    raise RuntimeError("notes table is neither v1 (content) nor v2 (body)")


def downgrade() -> None:
    raise NotImplementedError("v2 PKM rewrite is not downgradeable")


def _create_v2_tables(bind: sa.Connection) -> None:
    Base.metadata.create_all(
        bind=bind,
        tables=[t for t in Base.metadata.sorted_tables if t.name in _PKM_TABLES],
    )


def _drop_table(bind: sa.Connection, name: str) -> None:
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{name}" CASCADE'))
    else:
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{name}"'))


def _rows(bind: sa.Connection, tables: set[str], sql: str) -> list[dict[str, Any]]:
    table = sql.split(" FROM ", 1)[1].split()[0]
    if table not in tables:
        return []
    return [dict(row) for row in bind.execute(sa.text(sql)).mappings()]


def _markdown_from_v1_content(content: str | None) -> str:
    text = content or ""
    # Wrap a leading fence so parse_note_body cannot treat v1 content as YAML.
    if text.lstrip().startswith("---"):
        return "<!-- -->\n" + text
    return text


def _compose_v1_body(note: dict[str, Any]) -> str:
    status = "archived" if note.get("is_deleted") else "draft"
    title = note.get("title") or ""
    return compose_note_body(
        markdown_body=_markdown_from_v1_content(note.get("content")),
        status=status,
        title=title or None,
        extra_frontmatter={
            "type": note.get("type") or "BASE",
            "pinned": bool(note.get("pinned")),
            "color": note.get("color") or "",
        },
    )


def _updated_by(source_id: Any) -> str:
    if source_id is None:
        return "user"
    return f"sync:{source_id}"


def _naive_ts(value: Any) -> Any:
    """v2 DateTime columns are timezone-naive; live category/link stamps may be tz-aware."""
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _migrate_v1_pkm(bind: sa.Connection, tables: set[str]) -> None:
    # ponytail: loads the live PKM graph into memory; vaults here are small.
    notes = _rows(
        bind,
        tables,
        "SELECT id, title, content, type, version, pinned, color, created_at, "
        "updated_at, is_deleted, user_id, source_id FROM notes",
    )
    categories = _rows(
        bind,
        tables,
        "SELECT id, user_id, name, version, created_at, updated_at, is_deleted "
        "FROM categories",
    )
    note_categories = _rows(
        bind,
        tables,
        "SELECT note_id, category_id, version, created_at, updated_at, is_deleted "
        "FROM note_categories",
    )
    relationships = _rows(
        bind,
        tables,
        "SELECT note_a_id, note_b_id, type, version, created_at, updated_at, "
        "is_deleted FROM relationships",
    )

    note_ids = {int(row["id"]): new_id() for row in notes}
    category_ids = {int(row["id"]): new_id() for row in categories}

    for name in _V1_DROP_ORDER:
        _drop_table(bind, name)
    _create_v2_tables(bind)

    for note in notes:
        new_note_id = note_ids[int(note["id"])]
        body = _compose_v1_body(note)
        actor = _updated_by(note.get("source_id"))
        bind.execute(
            sa.text(
                "INSERT INTO notes (id, user_id, title, body, version, updated_by, "
                "created_at, updated_at, source_id) VALUES "
                "(:id, :user_id, :title, :body, :version, :updated_by, "
                ":created_at, :updated_at, :source_id)"
            ),
            {
                "id": new_note_id,
                "user_id": note["user_id"],
                "title": note.get("title") or "",
                "body": body,
                "version": note["version"],
                "updated_by": actor,
                "created_at": _naive_ts(note["created_at"]),
                "updated_at": _naive_ts(note["updated_at"]),
                "source_id": note.get("source_id"),
            },
        )
        bind.execute(
            sa.text(
                "INSERT INTO note_versions (note_id, version, body, actor, created_at) "
                "VALUES (:note_id, :version, :body, :actor, :created_at)"
            ),
            {
                "note_id": new_note_id,
                "version": note["version"],
                "body": body,
                "actor": actor,
                "created_at": _naive_ts(note["updated_at"]),
            },
        )
        title, plain = extract_search_text(body)
        bind.execute(
            sa.text(
                "INSERT INTO notesearch (note_id, user_id, content) "
                "VALUES (:note_id, :user_id, :content)"
            ),
            {
                "note_id": new_note_id,
                "user_id": note["user_id"],
                "content": normalize_for_search(title, plain),
            },
        )

    for category in categories:
        bind.execute(
            sa.text(
                "INSERT INTO categories (id, user_id, name, version, created_at, "
                "updated_at, is_deleted) VALUES "
                "(:id, :user_id, :name, :version, :created_at, :updated_at, :is_deleted)"
            ),
            {
                "id": category_ids[int(category["id"])],
                "user_id": category["user_id"],
                "name": category["name"],
                "version": category["version"],
                "created_at": _naive_ts(category["created_at"]),
                "updated_at": _naive_ts(category["updated_at"]),
                "is_deleted": bool(category.get("is_deleted")),
            },
        )

    for link in note_categories:
        new_note_id = note_ids.get(int(link["note_id"]))
        new_category_id = category_ids.get(int(link["category_id"]))
        if new_note_id is None or new_category_id is None:
            raise RuntimeError(
                "note_categories row references a missing note or category"
            )
        bind.execute(
            sa.text(
                "INSERT INTO note_categories (note_id, category_id, version, "
                "created_at, updated_at, is_deleted) VALUES "
                "(:note_id, :category_id, :version, :created_at, :updated_at, "
                ":is_deleted)"
            ),
            {
                "note_id": new_note_id,
                "category_id": new_category_id,
                "version": link["version"],
                "created_at": _naive_ts(link["created_at"]),
                "updated_at": _naive_ts(link["updated_at"]),
                "is_deleted": bool(link.get("is_deleted")),
            },
        )

    for rel in relationships:
        note_a = note_ids.get(int(rel["note_a_id"]))
        note_b = note_ids.get(int(rel["note_b_id"]))
        if note_a is None or note_b is None:
            raise RuntimeError("relationships row references a missing note")
        bind.execute(
            sa.text(
                "INSERT INTO relationships (note_a_id, note_b_id, type, version, "
                "created_at, updated_at, is_deleted) VALUES "
                "(:note_a_id, :note_b_id, :type, :version, :created_at, "
                ":updated_at, :is_deleted)"
            ),
            {
                "note_a_id": note_a,
                "note_b_id": note_b,
                "type": rel["type"],
                "version": rel["version"],
                "created_at": _naive_ts(rel["created_at"]),
                "updated_at": _naive_ts(rel["updated_at"]),
                "is_deleted": bool(rel.get("is_deleted")),
            },
        )
