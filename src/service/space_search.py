"""Keyword search over space path, title, body, and tags."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from models.space import NoteTag, SpaceFile
from service.space_files import get_owned_space, list_spaces, tags_for_files
from service.space_parse import decode_note_bytes, parse_note, stem_of


def _title(path: str, raw: bytes) -> str:
    title = parse_note(decode_note_bytes(raw)).frontmatter.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return stem_of(path)


def _hit(file_id: str, space_id: str, path: str, digest: str, raw: bytes) -> dict:
    return {
        "file_id": file_id,
        "space_id": space_id,
        "path": path,
        "content_sha256": digest,
        "title": _title(path, raw),
    }


async def search_space(session: AsyncSession, space_id: str, query: str) -> list[dict]:
    needle = query.strip()
    if not needle:
        return []
    if session.get_bind().dialect.name == "postgresql":
        rows = (
            await session.execute(
                text(
                    """
                    SELECT f.id, f.space_id, f.path, f.content_sha256, f.raw_bytes
                    FROM space_files f
                    WHERE f.space_id = :space_id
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
                {"space_id": space_id, "query": needle},
            )
        ).all()
        return [_hit(file_id, vid, path, digest, raw) for file_id, vid, path, digest, raw in rows]

    # shortcut: SQLite tests scan space files in Python; Postgres uses full-text
    files = (
        await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    ).scalars().all()
    tags: dict[str, list[str]] = {}
    for tag in (
        await session.execute(select(NoteTag).where(NoteTag.space_id == space_id))
    ).scalars().all():
        tags.setdefault(tag.file_id, []).append(tag.tag)
    lowered = needle.lower()
    hits = []
    for row in files:
        hay = " ".join(
            [row.path, _title(row.path, row.raw_bytes), decode_note_bytes(row.raw_bytes), " ".join(tags.get(row.id, []))]
        ).lower()
        if lowered in hay:
            hits.append(_hit(row.id, row.space_id, row.path, row.content_sha256, row.raw_bytes))
    hits.sort(key=lambda item: item["path"].lower())
    return hits


async def search_owned(
    session: AsyncSession,
    user_id: int,
    query: str,
    space_id: str | None = None,
    space_ids: list[str] | None = None,
    tag: str | None = None,
) -> list[dict]:
    spaces = (
        [await get_owned_space(session, space_id, user_id)]
        if space_id
        else await list_spaces(session, user_id)
    )
    if space_ids is not None:
        allowed = set(space_ids)
        spaces = [space for space in spaces if space.id in allowed]
    hits: list[dict] = []
    for space in spaces:
        for hit in await search_space(session, space.id, query):
            hit["space_name"] = space.name
            hits.append(hit)
    tags = await tags_for_files(session, [hit["file_id"] for hit in hits])
    for hit in hits:
        hit["tags"] = tags[hit["file_id"]]
    if tag:
        needle = tag.lstrip("#").lower()
        hits = [
            hit
            for hit in hits
            if any(
                item.lower() == needle or item.lower().startswith(needle + "/")
                for item in hit["tags"]
            )
        ]
    hits.sort(key=lambda item: (item["path"].lower(), item["file_id"]))
    return hits
