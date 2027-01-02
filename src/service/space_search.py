"""Hybrid search: max-normalized keyword score plus embedding cosine."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from models.space import NoteEmbedding, NoteTag, SpaceFile
from service.space_embed import (
    cosine,
    embed_query_vector,
    ensure_space_embeddings,
    unpack_embedding,
)
from service.space_files import get_owned_space, list_spaces, tags_for_files
from service.space_parse import decode_note_bytes, parse_note, stem_of

_PREVIEW_CHARS = 200
_HIT_CAP = 20
_SEMANTIC_MIN = 0.2  # drop weak cosine neighbours; keyword hits stay


def _title(path: str, raw: bytes) -> str:
    title = parse_note(decode_note_bytes(raw)).frontmatter.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return stem_of(path)


def _preview(raw: bytes) -> str:
    body = parse_note(decode_note_bytes(raw)).body
    if body.startswith("\ufeff"):
        body = body[1:]
    text = " ".join(body.split())
    return text[:_PREVIEW_CHARS]


def _hit(file_id: str, space_id: str, path: str, digest: str, raw: bytes) -> dict:
    return {
        "file_id": file_id,
        "space_id": space_id,
        "path": path,
        "content_sha256": digest,
        "title": _title(path, raw),
        "preview": _preview(raw),
    }


def _combine_scores(
    keyword: dict[str, float], semantic: dict[str, float]
) -> dict[str, float]:
    peak = max(keyword.values(), default=0.0)
    scores: dict[str, float] = {}
    for file_id in keyword.keys() | semantic.keys():
        kw = keyword.get(file_id, 0.0)
        scores[file_id] = (kw / peak if peak else 0.0) + semantic.get(file_id, 0.0)
    return scores


async def search_space(
    session: AsyncSession, space_id: str, query: str
) -> list[tuple[float, dict]]:
    needle = query.strip()
    if not needle:
        return []
    if session.get_bind().dialect.name == "postgresql":
        rows = (
            await session.execute(
                text(
                    """
                    SELECT f.id, f.space_id, f.path, f.content_sha256, f.raw_bytes,
                           ts_rank(
                             to_tsvector(
                               'simple',
                               f.path || ' ' || convert_from(f.raw_bytes, 'UTF8') || ' ' ||
                               coalesce((
                                   SELECT string_agg(t.tag, ' ')
                                   FROM note_tags t WHERE t.file_id = f.id
                               ), '')
                             ),
                             plainto_tsquery('simple', :query)
                           ) AS rank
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
                    ORDER BY rank DESC, f.path
                    """
                ),
                {"space_id": space_id, "query": needle},
            )
        ).all()
        return [
            (float(rank), _hit(file_id, vid, path, digest, raw))
            for file_id, vid, path, digest, raw, rank in rows
        ]

    # shortcut: SQLite tests scan space files in Python; Postgres uses ts_rank
    files = (
        await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    ).scalars().all()
    tags: dict[str, list[str]] = {}
    for tag in (
        await session.execute(select(NoteTag).where(NoteTag.space_id == space_id))
    ).scalars().all():
        tags.setdefault(tag.file_id, []).append(tag.tag)
    lowered = needle.lower()
    scored: list[tuple[float, dict]] = []
    for row in files:
        hay = " ".join(
            [row.path, _title(row.path, row.raw_bytes), decode_note_bytes(row.raw_bytes), " ".join(tags.get(row.id, []))]
        ).lower()
        if lowered in hay:
            scored.append(
                (
                    float(hay.count(lowered)),
                    _hit(row.id, row.space_id, row.path, row.content_sha256, row.raw_bytes),
                )
            )
    scored.sort(key=lambda item: (-item[0], item[1]["path"].lower()))
    return scored


async def _semantic_space(
    session: AsyncSession, space_id: str, query_vec: tuple[float, ...]
) -> list[tuple[float, str]]:
    await ensure_space_embeddings(session, space_id)
    rows = (
        await session.execute(select(NoteEmbedding).where(NoteEmbedding.space_id == space_id))
    ).scalars().all()
    best: dict[str, float] = {}
    for row in rows:
        score = cosine(query_vec, unpack_embedding(row.embedding))
        prev = best.get(row.file_id)
        if prev is None or score > prev:
            best[row.file_id] = score
    return sorted(((score, file_id) for file_id, score in best.items()), key=lambda item: (-item[0], item[1]))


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
    hits_by_id: dict[str, dict] = {}
    keyword_scores: dict[str, float] = {}
    semantic_scores: dict[str, float] = {}
    query_vec = embed_query_vector(query)
    for space in spaces:
        for rank, hit in await search_space(session, space.id, query):
            hit["space_name"] = space.name
            hits_by_id[hit["file_id"]] = hit
            keyword_scores[hit["file_id"]] = rank
        if query_vec is not None:
            for score, file_id in await _semantic_space(session, space.id, query_vec):
                if file_id in keyword_scores:
                    semantic_scores[file_id] = score
                    continue
                if score < _SEMANTIC_MIN:
                    continue
                semantic_scores[file_id] = score
                row = await session.get(SpaceFile, file_id)
                if row is None:
                    continue
                hit = _hit(row.id, row.space_id, row.path, row.content_sha256, row.raw_bytes)
                hit["space_name"] = space.name
                hits_by_id[file_id] = hit
    combined = (
        keyword_scores
        if query_vec is None
        else _combine_scores(keyword_scores, semantic_scores)
    )
    hits = [
        hits_by_id[file_id]
        for file_id in sorted(
            combined,
            key=lambda file_id: (
                -combined[file_id],
                hits_by_id[file_id]["path"].lower() if file_id in hits_by_id else "",
                file_id,
            ),
        )
        if file_id in hits_by_id
    ]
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
    if query_vec is not None:
        hits = hits[:_HIT_CAP]
    return hits
