"""Hybrid search: embeddings stored per chunk, preview on hits, score blend."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from models.space import NoteEmbedding
from service.space_embed import unpack_embedding
from service.space_files import create_space, delete_file, put_file
from service.space_search import _combine_scores, search_owned
from service.user import create_user

_DIM = 384
# Concept axes so related phrases share a direction without the real model.
_AXES = {
    "paris": 0,
    "france": 0,
    "french": 0,
    "capital": 0,
    "sourdough": 1,
    "starter": 1,
    "yeast": 1,
    "coffee": 2,
    "pour-over": 2,
    "grind": 2,
    "bread": 3,
    "flour": 3,
    "sourdough starter": 1,
}


def _stub_vector(text: str) -> list[float]:
    vec = [0.0] * _DIM
    lowered = text.lower()
    hit = False
    for phrase, axis in _AXES.items():
        if phrase in lowered:
            vec[axis] += 1.0
            hit = True
    if not hit:
        vec[10] = 1.0
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec]


@pytest.fixture
def stub_embedder(monkeypatch):
    """Load a deterministic 384-d stub instead of embedding-model weights."""
    pipeline = types.ModuleType("mini_embed.pipeline")

    def embed_query(embedder, root, text):
        return {"embedding": _stub_vector(text)}

    def index_note(embedder, root, title, body):
        return {
            "chunks": [
                {"ordinal": 0, "embedding": _stub_vector(f"{title}\n{body}")},
            ]
        }

    pipeline.embed_query = embed_query
    pipeline.index_note = index_note
    package = types.ModuleType("mini_embed")
    package.pipeline = pipeline
    monkeypatch.setitem(sys.modules, "mini_embed", package)
    monkeypatch.setitem(sys.modules, "mini_embed.pipeline", pipeline)
    monkeypatch.setattr(
        "service.space_embed._load",
        lambda: (object(), Path(".")),
    )


async def _user(session: AsyncSession, sample_user_data: dict):
    data = sample_user_data.copy()
    data["password_hash"] = get_password_hash(data.pop("password"))
    user = await create_user(session, data)
    await session.commit()
    return user


def test_combine_scores_adds_normalized_keyword_to_cosine():
    scores = _combine_scores(
        {"hit": 0.08, "weak": 0.04},
        {"hit": 0.20, "weak": 0.18, "near": 0.35},
    )
    assert scores["hit"] > scores["weak"] > scores["near"]
    assert scores["near"] == 0.35


@pytest.mark.asyncio
async def test_write_stores_chunk_vectors_and_search_returns_preview(
    stub_embedder, test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(
        test_db_session,
        space.id,
        "Alpha.md",
        b"---\ntitle: Alpha\n---\nThe capital of France is Paris.\n",
    )
    stored = (
        await test_db_session.execute(
            select(NoteEmbedding).where(NoteEmbedding.file_id == row.id)
        )
    ).scalars().all()
    assert stored
    assert stored[0].space_id == space.id
    assert len(unpack_embedding(stored[0].embedding)) == 384

    hits = await search_owned(test_db_session, user.id, "Paris")
    assert hits[0]["file_id"] == row.id
    assert "Paris" in hits[0]["preview"]
    assert "tags" in hits[0]

    await delete_file(test_db_session, space.id, row.id)
    gone = (
        await test_db_session.execute(
            select(NoteEmbedding).where(NoteEmbedding.file_id == row.id)
        )
    ).scalars().all()
    assert gone == []


@pytest.mark.asyncio
async def test_semantic_hit_without_shared_keyword(
    stub_embedder, test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    paris = await put_file(
        test_db_session,
        space.id,
        "Paris.md",
        b"Paris is the capital and largest city of France.\n",
    )
    await put_file(
        test_db_session,
        space.id,
        "Bread.md",
        b"Sourdough starter needs regular feeding with flour and water.\n",
    )
    hits = await search_owned(test_db_session, user.id, "French capital city")
    assert hits[0]["file_id"] == paris.id


@pytest.mark.asyncio
async def test_semantic_query_ranks_matching_note_first(
    stub_embedder, test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    starter = await put_file(
        test_db_session,
        space.id,
        "Starter.md",
        b"A sourdough starter is a live culture of wild yeast and bacteria.\n",
    )
    await put_file(
        test_db_session,
        space.id,
        "Coffee.md",
        b"Pour-over coffee depends on grind size, water temperature, and pour rate.\n",
    )
    hits = await search_owned(test_db_session, user.id, "sourdough")
    assert hits[0]["file_id"] == starter.id
    nonsense = await search_owned(test_db_session, user.id, "zzzznotaword")
    assert nonsense == []
