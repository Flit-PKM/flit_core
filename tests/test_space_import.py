"""Import of the existing Flit markdown-export ZIP format."""

from __future__ import annotations

import io
import zipfile

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from models.space import NoteRelationship, SpaceFile
from service.user import create_user
from service.space_files import create_space
from service.space_import import import_markdown_export_zip
from service.space_parse import decode_note_bytes, parse_note


async def _user(session: AsyncSession, sample_user_data: dict):
    data = sample_user_data.copy()
    data["password_hash"] = get_password_hash(data.pop("password"))
    user = await create_user(session, data)
    await session.commit()
    return user


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text.encode("utf-8"))
    return buf.getvalue()


def _export_note(
    title: str,
    note_id: int,
    body: str,
    *,
    categories: list[str] | None = None,
    rel_lines: list[str] | None = None,
) -> tuple[str, str]:
    cats = categories or []
    cat_yaml = "\n".join(f"  - {c}" for c in cats) if cats else "  []"
    if cats:
        cat_block = "categories:\n" + "\n".join(f"  - {c}" for c in cats)
    else:
        cat_block = "categories: []"
    text = (
        f"---\n"
        f"title: {title}\n"
        f"{cat_block}\n"
        f"created: 2024-01-15T12:00:00Z\n"
        f"updated: 2024-01-16T12:00:00Z\n"
        f"status: PUBLISHED\n"
        f"---\n"
        f"{body}"
    )
    if rel_lines:
        text += "\n## Relationships\n" + "\n".join(rel_lines) + "\n"
    elif not text.endswith("\n"):
        text += "\n"
    return f"{title}_{note_id}.md", text


@pytest.mark.asyncio
async def test_import_strips_id_maps_tags_and_keeps_own_relationships_heading(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Imported")
    name_a, text_a = _export_note(
        "Alpha",
        1,
        "See [[Beta_2]].\n\n## Relationships\nThis heading is part of the note.\n",
        categories=["Work"],
        rel_lines=["**Related To**: [[Beta_2]]"],
    )
    name_b, text_b = _export_note("Beta", 2, "Beta body.\n", categories=["Work"])
    await import_markdown_export_zip(
        test_db_session, space.id, _zip({name_a: text_a, name_b: text_b})
    )
    rows = (
        await test_db_session.execute(select(SpaceFile).where(SpaceFile.space_id == space.id))
    ).scalars().all()
    by_path = {r.path: r for r in rows}
    assert set(by_path) == {"Alpha.md", "Beta.md"}
    alpha = decode_note_bytes(by_path["Alpha.md"].raw_bytes)
    assert "status:" not in alpha
    assert "categories:" not in alpha
    parsed = parse_note(alpha)
    assert "Work" in [t.tag for t in parsed.tags]
    assert "## Relationships" in parsed.body
    assert "This heading is part of the note." in parsed.body
    assert "**Related To**" not in alpha
    assert "[[Beta]]" in alpha
    assert any(r.rel_type == "related" and r.link_target == "Beta" for r in parsed.relationships)
    assert "created:" in alpha
    assert "updated:" in alpha


@pytest.mark.asyncio
async def test_import_title_collision_gets_numeric_suffix(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Imported")
    name_a, text_a = _export_note("Same", 1, "One\n")
    name_b, text_b = _export_note("Same", 2, "Two\n")
    name_c, text_c = _export_note("same", 3, "Three\n")
    await import_markdown_export_zip(
        test_db_session,
        space.id,
        _zip({name_a: text_a, name_b: text_b, name_c: text_c}),
    )
    paths = {
        r.path
        for r in (
            await test_db_session.execute(
                select(SpaceFile).where(SpaceFile.space_id == space.id)
            )
        ).scalars().all()
    }
    assert paths == {"Same.md", "Same (2).md", "same (3).md"}


@pytest.mark.asyncio
async def test_import_append_pair_writes_follows_only_on_later_note(
    test_db_session: AsyncSession, sample_user_data: dict
):
    user = await _user(test_db_session, sample_user_data)
    space = await create_space(test_db_session, user.id, "Imported")
    name_a, text_a = _export_note(
        "A",
        1,
        "Earlier note.\n",
        rel_lines=["**Follows to**: [[B_2]]"],
    )
    name_b, text_b = _export_note(
        "B",
        2,
        "Later note.\n",
        rel_lines=["**Follows from**: [[A_1]]"],
    )
    await import_markdown_export_zip(
        test_db_session, space.id, _zip({name_a: text_a, name_b: text_b})
    )
    rows = (
        await test_db_session.execute(select(SpaceFile).where(SpaceFile.space_id == space.id))
    ).scalars().all()
    by_path = {r.path: r for r in rows}
    parsed_a = parse_note(decode_note_bytes(by_path["A.md"].raw_bytes))
    parsed_b = parse_note(decode_note_bytes(by_path["B.md"].raw_bytes))
    assert parsed_a.relationships == []
    assert [(r.rel_type, r.link_target) for r in parsed_b.relationships] == [("follows", "A")]
    rels = (
        await test_db_session.execute(
            select(NoteRelationship).where(NoteRelationship.space_id == space.id)
        )
    ).scalars().all()
    assert len(rels) == 1
    assert rels[0].rel_type == "follows"
    assert rels[0].source_file_id == by_path["B.md"].id
    assert rels[0].target_file_id == by_path["A.md"].id
    assert b"## Relationships" not in by_path["A.md"].raw_bytes
    assert b"## Relationships" not in by_path["B.md"].raw_bytes
