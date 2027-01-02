"""Rebuild derived link, tag, and relationship rows for a space file."""

from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.space import NoteLink, NoteRelationship, NoteTag, SpaceFile
from service.space_parse import decode_note_bytes, parse_note, stem_of


def note_title(path: str, raw: bytes) -> str:
    title = parse_note(decode_note_bytes(raw)).frontmatter.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return stem_of(path)
from service.space_ulid import new_ulid


def _norm_target(raw: str) -> str:
    text = raw.strip().replace("\\", "/")
    if text.lower().endswith(".md"):
        text = text[:-3]
    return text


async def _space_catalog(
    session: AsyncSession, space_id: str
) -> tuple[list[SpaceFile], dict[str, list[str]]]:
    result = await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    files = list(result.scalars().all())
    aliases: dict[str, list[str]] = {}
    for row in files:
        parsed = parse_note(decode_note_bytes(row.raw_bytes))
        aliases[row.id] = parsed.aliases
    return files, aliases


def resolve_target(
    raw_target: str,
    files: list[SpaceFile],
    aliases: dict[str, list[str]],
) -> str | None:
    target = _norm_target(raw_target)
    if not target:
        return None
    target_lower = target.lower()
    path_lower = target_lower if target_lower.endswith(".md") else f"{target_lower}.md"

    exact = [f for f in files if f.path_lower == path_lower or f.path_lower == target_lower]
    if len(exact) == 1:
        return exact[0].id
    if "/" in target:
        # Path-style targets still fall through to stem/alias if the exact path missed.
        pass

    stem = target.rsplit("/", 1)[-1].lower()
    stem_hits = [f for f in files if stem_of(f.path).lower() == stem]
    if len(stem_hits) == 1:
        return stem_hits[0].id

    alias_hits = [
        f
        for f in files
        if any(alias.lower() == target_lower or alias.lower() == stem for alias in aliases.get(f.id, []))
    ]
    if len(alias_hits) == 1:
        return alias_hits[0].id
    return None


async def reindex_file(session: AsyncSession, space_file: SpaceFile) -> None:
    await session.execute(delete(NoteLink).where(NoteLink.source_file_id == space_file.id))
    await session.execute(
        delete(NoteRelationship).where(NoteRelationship.source_file_id == space_file.id)
    )
    await session.execute(delete(NoteTag).where(NoteTag.file_id == space_file.id))

    parsed = parse_note(decode_note_bytes(space_file.raw_bytes))
    files, aliases = await _space_catalog(session, space_file.space_id)

    for link in parsed.links:
        target_id = None
        if link.link_kind != "external_url":
            target_id = resolve_target(link.raw_target, files, aliases)
        session.add(
            NoteLink(
                space_id=space_file.space_id,
                source_file_id=space_file.id,
                link_kind=link.link_kind,
                raw_target=link.raw_target,
                target_file_id=target_id,
                subpath=link.subpath,
                alias=link.alias,
                origin=link.origin,
            )
        )

    seen_rels: set[tuple[str, str]] = set()
    for rel in parsed.relationships:
        key = (rel.rel_type, rel.raw_target)
        if key in seen_rels:
            continue
        seen_rels.add(key)
        session.add(
            NoteRelationship(
                id=new_ulid(),
                space_id=space_file.space_id,
                source_file_id=space_file.id,
                target_file_id=resolve_target(rel.link_target, files, aliases),
                rel_type=rel.rel_type,
                raw_target=rel.raw_target,
            )
        )

    seen_tags: set[tuple[str, str]] = set()
    for tag in parsed.tags:
        key = (tag.tag.lower(), tag.origin)
        if key in seen_tags:
            continue
        seen_tags.add(key)
        session.add(
            NoteTag(
                space_id=space_file.space_id,
                file_id=space_file.id,
                tag=tag.tag,
                tag_lower=tag.tag.lower(),
                origin=tag.origin,
            )
        )
    await session.flush()


async def reresolve_space(session: AsyncSession, space_id: str) -> None:
    files, aliases = await _space_catalog(session, space_id)
    links = await session.execute(select(NoteLink).where(NoteLink.space_id == space_id))
    for link in links.scalars().all():
        if link.link_kind == "external_url":
            link.target_file_id = None
            continue
        link.target_file_id = resolve_target(link.raw_target, files, aliases)
    rels = await session.execute(
        select(NoteRelationship).where(NoteRelationship.space_id == space_id)
    )
    for rel in rels.scalars().all():
        inner = rel.raw_target
        if inner.startswith("[[") and inner.endswith("]]"):
            inner = inner[2:-2]
        target = inner.split("|", 1)[0].split("#", 1)[0].strip()
        rel.target_file_id = resolve_target(target, files, aliases)
    await session.flush()


async def unlink_deleted_file(session: AsyncSession, space_id: str, file_id: str) -> None:
    links = await session.execute(
        select(NoteLink).where(
            NoteLink.space_id == space_id, NoteLink.target_file_id == file_id
        )
    )
    for link in links.scalars().all():
        link.target_file_id = None
    rels = await session.execute(
        select(NoteRelationship).where(
            NoteRelationship.space_id == space_id,
            NoteRelationship.target_file_id == file_id,
        )
    )
    for rel in rels.scalars().all():
        rel.target_file_id = None
    await session.flush()


async def files_with_tag_prefix(
    session: AsyncSession, space_id: str, prefix: str
) -> list[str]:
    needle = prefix.lstrip("#").lower()
    result = await session.execute(
        select(NoteTag.file_id).where(
            NoteTag.space_id == space_id,
            or_(NoteTag.tag_lower == needle, NoteTag.tag_lower.startswith(needle + "/")),
        )
    )
    return sorted({row[0] for row in result.all()})


async def file_links(
    session: AsyncSession, space_id: str, file_id: str
) -> dict:
    outgoing = (
        await session.execute(
            select(NoteLink).where(
                NoteLink.space_id == space_id, NoteLink.source_file_id == file_id
            )
        )
    ).scalars().all()
    backlinks = (
        await session.execute(
            select(NoteLink).where(
                NoteLink.space_id == space_id, NoteLink.target_file_id == file_id
            )
        )
    ).scalars().all()
    rels_out = (
        await session.execute(
            select(NoteRelationship).where(
                NoteRelationship.space_id == space_id,
                NoteRelationship.source_file_id == file_id,
            )
        )
    ).scalars().all()
    rels_in = (
        await session.execute(
            select(NoteRelationship).where(
                NoteRelationship.space_id == space_id,
                NoteRelationship.target_file_id == file_id,
            )
        )
    ).scalars().all()
    inverse = {
        "follows": "followed_by",
        "contradicts": "contradicted_by",
        "supports": "supported_by",
        "similar_to": "similar_to",
        "references": "referenced_by",
        "related": "related",
    }
    return {
        "outgoing": list(outgoing),
        "backlinks": list(backlinks),
        "relationships": list(rels_out),
        "inverse_relationships": [
            {
                "id": rel.id,
                "rel_type": inverse.get(rel.rel_type, rel.rel_type),
                "source_file_id": rel.target_file_id,
                "target_file_id": rel.source_file_id,
                "raw_target": rel.raw_target,
            }
            for rel in rels_in
        ],
    }


async def followed_by(
    session: AsyncSession, space_id: str, file_id: str
) -> list[str]:
    result = await session.execute(
        select(NoteRelationship.source_file_id).where(
            NoteRelationship.space_id == space_id,
            NoteRelationship.target_file_id == file_id,
            NoteRelationship.rel_type == "follows",
        )
    )
    return [row[0] for row in result.all()]
