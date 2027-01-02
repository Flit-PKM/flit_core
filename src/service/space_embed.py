"""Chunk embeddings from the local flit-embed bundle."""

from __future__ import annotations

import logging
import os
import struct
import sys
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.space import NoteEmbedding, SpaceFile
from service.space_parse import decode_note_bytes, parse_note, stem_of

log = logging.getLogger(__name__)

_DIM = 384
_embedder = None
_root: Path | None = None
_unavailable = False


def model_dir() -> Path:
    raw = os.environ.get("FLIT_EMBED_MODEL_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / "embedding-model" / "flit-embed-v3"


def pack_embedding(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def unpack_embedding(raw: bytes) -> tuple[float, ...]:
    n = len(raw) // 4
    return struct.unpack(f"<{n}f", raw)


def _load():
    global _embedder, _root, _unavailable
    if _embedder is not None:
        return _embedder, _root
    if _unavailable:
        return None
    root = model_dir()
    if not (root / "weights.pt").is_file():
        _unavailable = True
        log.warning("embedding model missing at %s", root)
        return None
    try:
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from mini_embed.bundle import load_production_embedder

        _embedder, _root = load_production_embedder(root, device="cpu")
        return _embedder, _root
    except Exception:
        _unavailable = True
        log.exception("embedding model failed to load from %s", root)
        return None


def embed_query_vector(text: str) -> tuple[float, ...] | None:
    loaded = _load()
    if loaded is None:
        return None
    embedder, root = loaded
    from mini_embed.pipeline import embed_query

    values = embed_query(embedder, root, text)["embedding"]
    return tuple(float(x) for x in values)


def _note_title_body(row: SpaceFile) -> tuple[str, str]:
    parsed = parse_note(decode_note_bytes(row.raw_bytes))
    title = parsed.frontmatter.get("title")
    if not isinstance(title, str) or not title.strip():
        title = stem_of(row.path)
    body = parsed.body[1:] if parsed.body.startswith("\ufeff") else parsed.body
    return title, body


async def replace_file_embeddings(session: AsyncSession, row: SpaceFile) -> None:
    await session.execute(delete(NoteEmbedding).where(NoteEmbedding.file_id == row.id))
    loaded = _load()
    if loaded is None:
        return
    embedder, root = loaded
    from mini_embed.pipeline import index_note

    title, body = _note_title_body(row)
    chunks = index_note(embedder, root, title=title, body=body)["chunks"]
    for chunk in chunks:
        session.add(
            NoteEmbedding(
                file_id=row.id,
                ordinal=int(chunk["ordinal"]),
                space_id=row.space_id,
                embedding=pack_embedding(chunk["embedding"]),
            )
        )
    await session.flush()


async def ensure_space_embeddings(session: AsyncSession, space_id: str) -> None:
    if _load() is None:
        return
    files = (
        await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    ).scalars().all()
    if not files:
        return
    indexed = {
        row[0]
        for row in (
            await session.execute(
                select(NoteEmbedding.file_id).where(NoteEmbedding.space_id == space_id)
            )
        ).all()
    }
    for row in files:
        if row.id not in indexed:
            await replace_file_embeddings(session, row)


def cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))
