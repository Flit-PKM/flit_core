"""Keyword search over vault path, title, body, and tags."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from models.vault import NoteTag, VaultFile
from service.vault_parse import decode_note_bytes, parse_note, stem_of


def _title(path: str, raw: bytes) -> str:
    title = parse_note(decode_note_bytes(raw)).frontmatter.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return stem_of(path)


def _hit(file_id: str, path: str, digest: str, raw: bytes) -> dict:
    return {
        "file_id": file_id,
        "path": path,
        "content_sha256": digest,
        "title": _title(path, raw),
    }


async def search_vault(session: AsyncSession, vault_id: str, query: str) -> list[dict]:
    needle = query.strip()
    if not needle:
        return []
    if session.get_bind().dialect.name == "postgresql":
        rows = (
            await session.execute(
                text(
                    """
                    SELECT f.id, f.path, f.content_sha256, f.raw_bytes
                    FROM vault_files f
                    WHERE f.vault_id = :vault_id
                      AND to_tsvector(
                            'simple',
                            f.path || ' ' || convert_from(f.raw_bytes, 'UTF8') || ' ' ||
                            coalesce((
                                SELECT string_agg(t.tag, ' ')
                                FROM note_tags t WHERE t.file_id = f.id
                            ), '')
                          ) @@ plainto_tsquery('simple', :query)
                    ORDER BY f.path
                    """
                ),
                {"vault_id": vault_id, "query": needle},
            )
        ).all()
        return [_hit(file_id, path, digest, raw) for file_id, path, digest, raw in rows]

    # shortcut: SQLite tests scan vault files in Python; Postgres uses full-text
    files = (
        await session.execute(select(VaultFile).where(VaultFile.vault_id == vault_id))
    ).scalars().all()
    tags: dict[str, list[str]] = {}
    for tag in (
        await session.execute(select(NoteTag).where(NoteTag.vault_id == vault_id))
    ).scalars().all():
        tags.setdefault(tag.file_id, []).append(tag.tag)
    lowered = needle.lower()
    hits = []
    for row in files:
        hay = " ".join(
            [row.path, _title(row.path, row.raw_bytes), decode_note_bytes(row.raw_bytes), " ".join(tags.get(row.id, []))]
        ).lower()
        if lowered in hay:
            hits.append(_hit(row.id, row.path, row.content_sha256, row.raw_bytes))
    hits.sort(key=lambda item: item["path"].lower())
    return hits
