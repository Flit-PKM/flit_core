"""Space file writes, round trip, resolution, tags, rename, delete, append."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import models  # noqa: F401 — register metadata for the concurrent-write engine
from auth.password import get_password_hash
from models.base import Base
from models.space import NoteLink, NoteRelationship, NoteTag, Space, SyncEvent, SpaceFile
from service.user import create_user
from service.space_files import (
    append_note,
    create_space,
    delete_file,
    get_file,
    put_file,
    rename_file,
)
from service.space_index import files_with_tag_prefix, followed_by
from service.space_parse import decode_note_bytes, parse_note


async def _user(session: AsyncSession, sample_user_data: dict):
    data = sample_user_data.copy()
    data["password_hash"] = get_password_hash(data.pop("password"))
    user = await create_user(session, data)
    await session.commit()
    return user


ROUND_TRIP_FIXTURES = [
    b"---\ntitle: Plain\n---\nHello\n",
    b"---\r\ntitle: CRLF\r\ntags: [a]\r\n---\r\nBody\r\n",
    "\ufeff---\ntitle: BOM\n---\nBody\n".encode("utf-8"),
    "---\ntitle: Uni\n---\nna\u00efve \u2014 \u65e5\u672c\u8a9e\n".encode("utf-8"),
    b"---\naliases:\n  - Spec\n---\nSee [[Other#Heading]] and ![[Other#^blk]].\n",
    b"```\ncode [[NotALink]]\n```\nAfter.\n",
    b"---\n---\nEmpty fm\n",
    b"No frontmatter at all.\n",
]


@pytest.mark.asyncio
async def test_byte_exact_round_trip(test_db_session: AsyncSession, sample_user_data: dict):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    for i, raw in enumerate(ROUND_TRIP_FIXTURES):
        row = await put_file(test_db_session, space.id, f"n{i}.md", raw)
        loaded = await get_file(test_db_session, space.id, row.id)
        assert loaded.raw_bytes == raw
        assert loaded.byte_size == len(raw)
    await test_db_session.commit()


@pytest.mark.asyncio
async def test_path_unique_case_insensitive(test_db_session: AsyncSession, sample_user_data: dict):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    await put_file(test_db_session, space.id, "Notes/Todo.md", b"a\n")
    with pytest.raises(Exception):
        await put_file(test_db_session, space.id, "Notes/todo.md", b"b\n")


@pytest.mark.asyncio
async def test_link_resolution_path_stem_alias(test_db_session: AsyncSession, sample_user_data: dict):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    target = await put_file(
        test_db_session,
        space.id,
        "Projects/Sync Spec.md",
        b"---\naliases:\n  - Flit Sync Spec\n---\nTarget\n",
    )
    source = await put_file(
        test_db_session,
        space.id,
        "Inbox.md",
        b"[[Projects/Sync Spec]] [[Sync Spec]] [[Flit Sync Spec]] [[Missing]]\n",
    )
    links = (
        await test_db_session.execute(
            select(NoteLink).where(NoteLink.source_file_id == source.id)
        )
    ).scalars().all()
    by_raw = {lnk.raw_target: lnk.target_file_id for lnk in links}
    assert by_raw["Projects/Sync Spec"] == target.id
    assert by_raw["Sync Spec"] == target.id
    assert by_raw["Flit Sync Spec"] == target.id
    assert by_raw["Missing"] is None


@pytest.mark.asyncio
async def test_unresolved_reresolves_when_target_created(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    source = await put_file(test_db_session, space.id, "A.md", b"See [[Later]]\n")
    link = (
        await test_db_session.execute(
            select(NoteLink).where(NoteLink.source_file_id == source.id)
        )
    ).scalar_one()
    assert link.target_file_id is None
    later = await put_file(test_db_session, space.id, "Later.md", b"here\n")
    await test_db_session.refresh(link)
    link = (
        await test_db_session.execute(
            select(NoteLink).where(NoteLink.source_file_id == source.id)
        )
    ).scalar_one()
    assert link.target_file_id == later.id


@pytest.mark.asyncio
async def test_nested_tag_prefix_query(test_db_session: AsyncSession, sample_user_data: dict):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    a = await put_file(test_db_session, space.id, "A.md", b"#project/flit\n")
    b = await put_file(test_db_session, space.id, "B.md", b"#project\n")
    c = await put_file(test_db_session, space.id, "C.md", b"#other\n")
    hits = await files_with_tag_prefix(test_db_session, space.id, "project")
    assert set(hits) == {a.id, b.id}
    assert c.id not in hits
    tags = (
        await test_db_session.execute(select(NoteTag).where(NoteTag.file_id == a.id))
    ).scalars().all()
    assert tags[0].tag == "project/flit"


@pytest.mark.asyncio
async def test_rename_rewrites_wikilinks_and_relationships(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    target = await put_file(test_db_session, space.id, "Old Name.md", b"Target\n")
    source = await put_file(
        test_db_session,
        space.id,
        "Source.md",
        b'---\nrelated:\n  - "[[Old Name]]"\n---\nSee [[Old Name]] and [[Old Name|Alias]].\n',
    )
    await rename_file(test_db_session, space.id, target.id, "New Name.md")
    source = await get_file(test_db_session, space.id, source.id)
    text = decode_note_bytes(source.raw_bytes)
    assert "[[New Name]]" in text
    assert "[[New Name|Alias]]" in text
    assert "[[Old Name]]" not in text
    parsed = parse_note(text)
    assert any(r.link_target == "New Name" for r in parsed.relationships)


@pytest.mark.asyncio
async def test_delete_leaves_tombstone_and_unresolved_links(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    target = await put_file(test_db_session, space.id, "Gone.md", b"x\n")
    source = await put_file(
        test_db_session,
        space.id,
        "Keep.md",
        b'---\nfollows:\n  - "[[Gone]]"\n---\n[[Gone]]\n',
    )
    await delete_file(test_db_session, space.id, target.id)
    gone = await test_db_session.get(SpaceFile, target.id)
    assert gone is None
    events = (
        await test_db_session.execute(
            select(SyncEvent).where(
                SyncEvent.space_id == space.id, SyncEvent.event_type == "delete"
            )
        )
    ).scalars().all()
    assert len(events) == 1
    assert events[0].file_id == target.id
    rel = (
        await test_db_session.execute(
            select(NoteRelationship).where(NoteRelationship.source_file_id == source.id)
        )
    ).scalar_one()
    assert rel.target_file_id is None
    keep = await get_file(test_db_session, space.id, source.id)
    assert b"[[Gone]]" in keep.raw_bytes


@pytest.mark.asyncio
async def test_append_writes_follows_on_new_note_only(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Main")
    original = await put_file(
        test_db_session, space.id, "Alpha.md", b"---\ntitle: Alpha\n---\nFirst\n"
    )
    appended = await append_note(
        test_db_session, space.id, original.id, "Beta.md", b"Second\n"
    )
    new_text = decode_note_bytes(appended.raw_bytes)
    parsed_new = parse_note(new_text)
    assert any(r.rel_type == "follows" and r.link_target == "Alpha" for r in parsed_new.relationships)
    original_after = await get_file(test_db_session, space.id, original.id)
    parsed_old = parse_note(decode_note_bytes(original_after.raw_bytes))
    assert parsed_old.relationships == []
    assert b"follows:" not in original_after.raw_bytes
    inverse = await followed_by(test_db_session, space.id, original.id)
    assert inverse == [appended.id]
    rel = (
        await test_db_session.execute(
            select(NoteRelationship).where(
                NoteRelationship.source_file_id == appended.id,
                NoteRelationship.rel_type == "follows",
            )
        )
    ).scalar_one()
    assert rel.target_file_id == original.id


@pytest.mark.asyncio
async def test_concurrent_creates_allocate_distinct_sync_seqs(
    tmp_path, sample_user_data: dict
):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'spaces.db'}",
        connect_args={"timeout": 10},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as setup:
        user = await _user(setup, sample_user_data)
        space = await create_space(setup, user.id, "Main")
        await setup.commit()
        space_id = space.id

    async def _create(path: str) -> None:
        async with session_factory() as session:
            await put_file(session, space_id, path, f"{path}\n".encode())
            await session.commit()

    await asyncio.gather(
        _create("A.md"),
        _create("B.md"),
        _create("C.md"),
        _create("D.md"),
    )

    async with session_factory() as session:
        files = (
            await session.execute(select(SpaceFile.path).where(SpaceFile.space_id == space_id))
        ).scalars().all()
        seqs = (
            await session.execute(
                select(SyncEvent.seq).where(SyncEvent.space_id == space_id).order_by(SyncEvent.seq)
            )
        ).scalars().all()
        space = await session.get(Space, space_id)
        assert sorted(files) == ["A.md", "B.md", "C.md", "D.md"]
        assert list(seqs) == [1, 2, 3, 4]
        assert space is not None and space.last_seq == 4

    await engine.dispose()
