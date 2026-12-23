"""v1 PKM rows survive the v2_pkm_004 transform on a throwaway database."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

import asyncpg
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.ext.asyncio import create_async_engine

from config import settings
from ids import ULID_LEN
from service.note_markdown import parse_note_body

_REVISION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "v2_pkm_004.py"


def _pg_params() -> dict:
    parsed = urlparse(settings.DATABASE_URL.replace("+asyncpg", ""))
    return {
        "host": parsed.hostname,
        "port": parsed.port or 5432,
        "user": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
    }


def _load_revision():
    spec = importlib.util.spec_from_file_location("v2_pkm_004", _REVISION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _create_v1_schema(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE users (
            id SERIAL PRIMARY KEY,
            email VARCHAR NOT NULL UNIQUE,
            username VARCHAR NOT NULL
        );
        CREATE TABLE connected_apps (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            app_slug VARCHAR(64) NOT NULL,
            device_name VARCHAR(255) NOT NULL
        );
        CREATE TABLE notes (
            id SERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            type VARCHAR(20) NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP NOT NULL,
            updated_at TIMESTAMP NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id),
            source_id INTEGER REFERENCES connected_apps(id),
            is_deleted BOOLEAN NOT NULL,
            pinned BOOLEAN NOT NULL,
            color VARCHAR NOT NULL,
            state_hash VARCHAR(64) NOT NULL
        );
        CREATE TABLE categories (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL,
            user_id INTEGER REFERENCES users(id),
            version INTEGER NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            is_deleted BOOLEAN NOT NULL
        );
        CREATE TABLE note_categories (
            note_id INTEGER NOT NULL REFERENCES notes(id),
            category_id INTEGER NOT NULL REFERENCES categories(id),
            version INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            is_deleted BOOLEAN NOT NULL,
            PRIMARY KEY (note_id, category_id)
        );
        CREATE TABLE relationships (
            note_a_id INTEGER NOT NULL REFERENCES notes(id),
            note_b_id INTEGER NOT NULL REFERENCES notes(id),
            type VARCHAR(20) NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            is_deleted BOOLEAN NOT NULL,
            PRIMARY KEY (note_a_id, note_b_id)
        );
        CREATE TABLE notesearch (
            note_id INTEGER PRIMARY KEY REFERENCES notes(id),
            user_id INTEGER NOT NULL REFERENCES users(id),
            content TEXT NOT NULL
        );
        """
    )


@pytest.mark.asyncio
async def test_v1_note_category_relationship_survive_migration() -> None:
    params = _pg_params()
    db_name = f"flit_v2_migrate_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(**params, database="postgres")
    try:
        await admin.execute(f'CREATE DATABASE "{db_name}"')
    finally:
        await admin.close()

    revision = _load_revision()
    engine = None
    try:
        setup = await asyncpg.connect(**params, database=db_name)
        try:
            await _create_v1_schema(setup)
            user_id = await setup.fetchval(
                "INSERT INTO users (email, username) VALUES ($1, $2) RETURNING id",
                "keep@example.com",
                "keeper",
            )
            note_a = await setup.fetchval(
                """
                INSERT INTO notes (
                    title, content, type, version, created_at, updated_at,
                    user_id, is_deleted, pinned, color, state_hash
                ) VALUES (
                    $1, $2, 'BASE', 3, NOW(), NOW(), $3, FALSE, TRUE, 'blue', $4
                ) RETURNING id
                """,
                "Alpha",
                "---\nnot: frontmatter\n---\nkept body",
                user_id,
                "a" * 64,
            )
            note_b = await setup.fetchval(
                """
                INSERT INTO notes (
                    title, content, type, version, created_at, updated_at,
                    user_id, is_deleted, pinned, color, state_hash
                ) VALUES (
                    $1, $2, 'INSIGHT', 1, NOW(), NOW(), $3, FALSE, FALSE, '', $4
                ) RETURNING id
                """,
                "Beta",
                "second note",
                user_id,
                "b" * 64,
            )
            category_id = await setup.fetchval(
                """
                INSERT INTO categories (
                    name, created_at, user_id, version, updated_at, is_deleted
                ) VALUES ($1, NOW(), $2, 2, NOW(), FALSE) RETURNING id
                """,
                "Inbox",
                user_id,
            )
            await setup.execute(
                """
                INSERT INTO note_categories (
                    note_id, category_id, version, created_at, updated_at, is_deleted
                ) VALUES ($1, $2, 1, NOW(), NOW(), FALSE)
                """,
                note_a,
                category_id,
            )
            await setup.execute(
                """
                INSERT INTO relationships (
                    note_a_id, note_b_id, type, version, created_at, updated_at, is_deleted
                ) VALUES ($1, $2, 'RELATED_TO', 1, NOW(), NOW(), FALSE)
                """,
                note_a,
                note_b,
            )
        finally:
            await setup.close()

        engine = create_async_engine(
            settings.DATABASE_URL.rsplit("/", 1)[0] + f"/{db_name}"
        )

        def _upgrade(sync_conn) -> None:
            context = MigrationContext.configure(sync_conn)
            with Operations.context(context):
                revision.upgrade()

        async with engine.begin() as conn:
            await conn.run_sync(_upgrade)

        check = await asyncpg.connect(**params, database=db_name)
        try:
            notes = await check.fetch(
                "SELECT id, user_id, title, body, version FROM notes ORDER BY title"
            )
            assert len(notes) == 2
            assert all(isinstance(row["id"], str) and len(row["id"]) == ULID_LEN for row in notes)
            by_title = {row["title"]: row for row in notes}
            alpha = parse_note_body(by_title["Alpha"]["body"])
            assert alpha.title == "Alpha"
            assert alpha.status == "draft"
            assert "kept body" in alpha.markdown_body
            assert "not: frontmatter" in alpha.markdown_body
            assert alpha.frontmatter["type"] == "BASE"
            assert alpha.frontmatter["pinned"] is True
            assert alpha.frontmatter["color"] == "blue"
            assert by_title["Alpha"]["version"] == 3
            assert by_title["Alpha"]["user_id"] == user_id
            beta = parse_note_body(by_title["Beta"]["body"])
            assert beta.title == "Beta"
            assert "second note" in beta.markdown_body

            categories = await check.fetch("SELECT id, name, user_id FROM categories")
            assert len(categories) == 1
            assert categories[0]["name"] == "Inbox"
            assert len(categories[0]["id"]) == ULID_LEN
            assert categories[0]["user_id"] == user_id

            links = await check.fetch("SELECT note_id, category_id FROM note_categories")
            assert len(links) == 1
            assert links[0]["note_id"] == by_title["Alpha"]["id"]
            assert links[0]["category_id"] == categories[0]["id"]

            rels = await check.fetch(
                "SELECT note_a_id, note_b_id, type FROM relationships"
            )
            assert len(rels) == 1
            assert {rels[0]["note_a_id"], rels[0]["note_b_id"]} == {
                by_title["Alpha"]["id"],
                by_title["Beta"]["id"],
            }
            assert rels[0]["type"] == "RELATED_TO"

            assert await check.fetchval("SELECT count(*) FROM users") == 1
            assert await check.fetchval("SELECT email FROM users") == "keep@example.com"
            assert await check.fetchval("SELECT count(*) FROM note_versions") == 2
            assert await check.fetchval("SELECT count(*) FROM notesearch") == 2
        finally:
            await check.close()
    finally:
        if engine is not None:
            await engine.dispose()
        admin = await asyncpg.connect(**params, database="postgres")
        try:
            await admin.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = $1 AND pid <> pg_backend_pid()
                """,
                db_name,
            )
            await admin.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
        finally:
            await admin.close()
