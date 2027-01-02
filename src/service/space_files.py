"""Space and Markdown file writes."""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import zipfile
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError, ValidationError
from models.mcp_space_grant import McpSpaceGrant
from models.space import (
    FileRevision,
    FileSuggestion,
    NoteEmbedding,
    NoteLink,
    NoteRelationship,
    NoteTag,
    SyncEvent,
    Space,
    SpaceFile,
)
from service.space_frontmatter import (
    append_frontmatter_list_value,
    remove_frontmatter_key,
    replace_wikilink_targets,
    set_frontmatter_list,
)
from service.space_embed import replace_file_embeddings
from service.space_index import (
    _space_catalog,
    reindex_file,
    reresolve_space,
    resolve_target,
    unlink_deleted_file,
)
from service.space_parse import (
    RELATIONSHIP_TYPES,
    _iter_unmasked_spans,
    _tags_from_fm,
    content_has_frontmatter,
    decode_note_bytes,
    encode_note_text,
    load_frontmatter,
    parse_note,
    rewrite_inline_tag,
    split_frontmatter,
    stem_of,
)
from service.space_ulid import new_ulid, normalize_ulid


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def normalize_space_path(path: str) -> str:
    text = unicodedata.normalize("NFC", path.replace("\\", "/").strip())
    if not text or text.startswith("/") or text.startswith("./"):
        raise ValidationError("path must be a space-relative POSIX path")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValidationError("path must be a space-relative POSIX path")
    if not text.lower().endswith(".md"):
        raise ValidationError("Flit stores .md notes only")
    return text


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_space(
    session: AsyncSession,
    user_id: int,
    name: str,
    *,
    space_id: str | None = None,
) -> Space:
    space = Space(
        id=normalize_ulid(space_id) if space_id else new_ulid(),
        user_id=user_id,
        name=name,
        last_seq=0,
    )
    session.add(space)
    await session.flush()
    return space


async def get_space(session: AsyncSession, space_id: str) -> Space:
    space = await session.get(Space, space_id)
    if space is None:
        raise NotFoundError("space not found")
    return space


async def _lock_space(session: AsyncSession, space_id: str) -> Space:
    # Dummy UPDATE takes a row lock on Postgres and a reserved lock on SQLite.
    result = await session.execute(
        update(Space).where(Space.id == space_id).values(last_seq=Space.last_seq)
    )
    if result.rowcount != 1:
        raise NotFoundError("space not found")
    space = await session.get(Space, space_id, populate_existing=True)
    if space is None:
        raise NotFoundError("space not found")
    return space


async def get_owned_space(session: AsyncSession, space_id: str, user_id: int) -> Space:
    space = await get_space(session, space_id)
    if space.user_id != user_id:
        raise NotFoundError("space not found")
    return space


async def list_spaces(session: AsyncSession, user_id: int) -> list[Space]:
    result = await session.execute(
        select(Space).where(Space.user_id == user_id).order_by(Space.created_at, Space.id)
    )
    return list(result.scalars().all())


async def default_space(session: AsyncSession, user_id: int) -> Space:
    spaces = await list_spaces(session, user_id)
    if spaces:
        return spaces[0]
    return await create_space(session, user_id, "Notes")


async def resolve_space_ref(session: AsyncSession, user_id: int, space: str | None) -> Space:
    if not space:
        return await default_space(session, user_id)
    try:
        return await get_owned_space(session, space, user_id)
    except NotFoundError:
        pass
    matches = [row for row in await list_spaces(session, user_id) if row.name == space]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValidationError("space name is ambiguous")
    raise NotFoundError("space not found")


async def rename_space(session: AsyncSession, space_id: str, user_id: int, name: str) -> Space:
    space = await get_owned_space(session, space_id, user_id)
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("name is required")
    space.name = cleaned
    await session.flush()
    return space


async def export_owned_space(
    session: AsyncSession, space_id: str, user_id: int
) -> tuple[str, bytes]:
    space = await get_owned_space(session, space_id, user_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for row in await list_files(session, space.id):
            zf.writestr(row.path, row.raw_bytes)
    return space.name, buf.getvalue()


async def delete_space(session: AsyncSession, space_id: str, user_id: int) -> None:
    space = await get_owned_space(session, space_id, user_id)
    file_ids_result = await session.execute(
        select(SpaceFile.id).where(SpaceFile.space_id == space.id)
    )
    file_ids = [row[0] for row in file_ids_result.all()]
    await session.execute(delete(FileSuggestion).where(FileSuggestion.space_id == space.id))
    await session.execute(delete(NoteTag).where(NoteTag.space_id == space.id))
    await session.execute(delete(NoteEmbedding).where(NoteEmbedding.space_id == space.id))
    await session.execute(delete(NoteRelationship).where(NoteRelationship.space_id == space.id))
    await session.execute(delete(NoteLink).where(NoteLink.space_id == space.id))
    await session.execute(delete(SyncEvent).where(SyncEvent.space_id == space.id))
    if file_ids:
        await session.execute(delete(FileRevision).where(FileRevision.file_id.in_(file_ids)))
    await session.execute(delete(SpaceFile).where(SpaceFile.space_id == space.id))
    await session.execute(delete(McpSpaceGrant).where(McpSpaceGrant.space_id == space.id))
    await session.delete(space)
    await session.flush()


async def list_files(session: AsyncSession, space_id: str) -> list[SpaceFile]:
    result = await session.execute(
        select(SpaceFile).where(SpaceFile.space_id == space_id).order_by(SpaceFile.path)
    )
    return list(result.scalars().all())


async def list_owned_files(
    session: AsyncSession,
    user_id: int,
    *,
    space_id: str | None = None,
    tag: str | None = None,
    pinned: bool | None = None,
) -> list[SpaceFile]:
    stmt = select(SpaceFile).join(Space, Space.id == SpaceFile.space_id).where(Space.user_id == user_id)
    if space_id:
        await get_owned_space(session, space_id, user_id)
        stmt = stmt.where(SpaceFile.space_id == space_id)
    if pinned is not None:
        stmt = stmt.where(SpaceFile.pinned == pinned)
    if tag:
        needle = tag.lstrip("#").lower()
        stmt = stmt.join(NoteTag, NoteTag.file_id == SpaceFile.id).where(
            or_(NoteTag.tag_lower == needle, NoteTag.tag_lower.startswith(needle + "/"))
        )
    result = await session.execute(
        stmt.order_by(SpaceFile.pinned.desc(), SpaceFile.updated_at.desc(), SpaceFile.id).distinct()
    )
    return list(result.scalars().all())


async def tags_for_files(session: AsyncSession, file_ids: list[str]) -> dict[str, list[str]]:
    tags = {file_id: [] for file_id in file_ids}
    if not file_ids:
        return tags
    seen = {file_id: set() for file_id in file_ids}
    rows = (
        await session.execute(
            select(NoteTag.file_id, NoteTag.tag, NoteTag.tag_lower)
            .where(NoteTag.file_id.in_(file_ids))
            .order_by(NoteTag.tag)
        )
    ).all()
    for file_id, tag, tag_lower in rows:
        if tag_lower in seen[file_id]:
            continue
        seen[file_id].add(tag_lower)
        tags[file_id].append(tag)
    return tags


async def get_file_by_path(session: AsyncSession, space_id: str, path: str) -> SpaceFile:
    path = normalize_space_path(path)
    result = await session.execute(
        select(SpaceFile).where(
            SpaceFile.space_id == space_id,
            SpaceFile.path_lower == path.lower(),
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError("file not found")
    return row


async def get_file(session: AsyncSession, space_id: str, file_id: str) -> SpaceFile:
    row = await session.get(SpaceFile, file_id)
    if row is None or row.space_id != space_id:
        raise NotFoundError("file not found")
    return row


async def get_owned_file(session: AsyncSession, file_id: str, user_id: int) -> SpaceFile:
    row = await session.get(SpaceFile, file_id)
    if row is None:
        raise NotFoundError("file not found")
    await get_owned_space(session, row.space_id, user_id)
    return row


async def _path_taken(
    session: AsyncSession, space_id: str, path: str, *, exclude_id: str | None = None
) -> bool:
    result = await session.execute(
        select(SpaceFile.id).where(
            SpaceFile.space_id == space_id,
            SpaceFile.path_lower == path.lower(),
        )
    )
    found = result.scalar_one_or_none()
    if found is None:
        return False
    return exclude_id is None or found != exclude_id


async def _next_seq(session: AsyncSession, space: Space) -> int:
    space.last_seq = int(space.last_seq) + 1
    await session.flush()
    return int(space.last_seq)


async def _emit(
    session: AsyncSession,
    space: Space,
    *,
    file_id: str,
    rev: int,
    event_type: str,
    path: str,
    content_sha256: str,
    actor: str,
    prev_path: str | None = None,
) -> None:
    seq = await _next_seq(session, space)
    session.add(
        SyncEvent(
            space_id=space.id,
            seq=seq,
            file_id=file_id,
            rev=rev,
            event_type=event_type,
            path=path,
            prev_path=prev_path,
            content_sha256=content_sha256,
            actor=actor,
        )
    )


async def _append_revision(
    session: AsyncSession,
    row: SpaceFile,
    *,
    actor: str,
    parent_rev: int | None,
) -> None:
    session.add(
        FileRevision(
            file_id=row.id,
            rev=row.rev,
            path=row.path,
            content_sha256=row.content_sha256,
            raw_bytes=row.raw_bytes,
            parent_rev=parent_rev,
            actor=actor,
        )
    )


def link_target_for_path(path: str, files: list[SpaceFile]) -> str:
    stem = stem_of(path)
    same = [f for f in files if stem_of(f.path).lower() == stem.lower()]
    if len(same) == 1:
        return stem
    if path.lower().endswith(".md"):
        return path[:-3]
    return path


async def put_file(
    session: AsyncSession,
    space_id: str,
    path: str,
    raw: bytes,
    *,
    file_id: str | None = None,
    actor: str = "user",
    base_sha256: str | None = None,
) -> SpaceFile:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("note must be UTF-8 Markdown") from exc

    space = await _lock_space(session, space_id)
    path = normalize_space_path(path)
    digest = sha256_hex(raw)
    now = _now()

    existing: SpaceFile | None = None
    if file_id:
        file_id = normalize_ulid(file_id)
        existing = await session.get(SpaceFile, file_id)
        if existing is not None and existing.space_id != space_id:
            raise ConflictError("file_id belongs to another space")

    if existing is None:
        if await _path_taken(session, space_id, path):
            raise ConflictError("path already exists in this space")
        row = SpaceFile(
            id=file_id or new_ulid(),
            space_id=space_id,
            path=path,
            rev=1,
            content_sha256=digest,
            raw_bytes=raw,
            byte_size=len(raw),
            pinned=False,
            updated_by=actor,
            updated_at=now,
            created_at=now,
        )
        session.add(row)
        await session.flush()
        await _append_revision(session, row, actor=actor, parent_rev=None)
        await _emit(
            session,
            space,
            file_id=row.id,
            rev=row.rev,
            event_type="upsert",
            path=row.path,
            content_sha256=row.content_sha256,
            actor=actor,
        )
        await reindex_file(session, row)
        await replace_file_embeddings(session, row)
        await reresolve_space(session, space_id)
        return row

    if existing.path != path:
        raise ValidationError("use rename_file to change path")
    if base_sha256 is not None and existing.content_sha256 != base_sha256:
        raise ConflictError("base_sha256 does not match current content")
    old_text = decode_note_bytes(existing.raw_bytes)
    parent = existing.rev
    existing.rev = parent + 1
    existing.content_sha256 = digest
    existing.raw_bytes = raw
    existing.byte_size = len(raw)
    existing.updated_by = actor
    existing.updated_at = now
    await session.flush()
    await _append_revision(session, existing, actor=actor, parent_rev=parent)
    await _emit(
        session,
        space,
        file_id=existing.id,
        rev=existing.rev,
        event_type="upsert",
        path=existing.path,
        content_sha256=existing.content_sha256,
        actor=actor,
    )
    await reindex_file(session, existing)
    await replace_file_embeddings(session, existing)
    await reresolve_space(session, space_id)
    from service.space_suggestions import remap_pending_after_write

    await remap_pending_after_write(
        session, existing.id, old_text, decode_note_bytes(raw), digest
    )
    return existing


def _rewrite_markdown_links(text: str, replacements: dict[str, str]) -> str:
    if not replacements:
        return text
    lowered = {k.lower(): v for k, v in replacements.items()}

    def repl(match):
        dest = match.group(2)
        raw = dest.strip()
        wrapped = raw.startswith("<") and raw.endswith(">")
        core = raw[1:-1] if wrapped else raw
        sub = ""
        path = core
        if "#" in core and not core.lower().startswith(("http://", "https://")):
            path, rest = core.split("#", 1)
            sub = "#" + rest
        key = path.strip()
        new = lowered.get(key.lower())
        if new is None and key.lower().endswith(".md"):
            new = lowered.get(key[:-3].lower())
        if new is None:
            stem = key.rsplit("/", 1)[-1]
            new = lowered.get(stem.lower())
            if new is not None and "/" in key:
                folder = key.rsplit("/", 1)[0]
                new = f"{folder}/{new}" if not new.lower().endswith(".md") else new
        if new is None:
            return match.group(0)
        if not new.lower().endswith(".md") and key.lower().endswith(".md"):
            new = new + ".md"
        rebuilt = new + sub
        if wrapped:
            rebuilt = f"<{rebuilt}>"
        return f"[{match.group(1)}]({rebuilt})"

    spans = _iter_unmasked_spans(text)
    if not spans:
        return text
    out: list[str] = []
    cursor = 0
    pattern = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)]+)\)")
    for start, end in spans:
        out.append(text[cursor:start])
        out.append(pattern.sub(repl, text[start:end]))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


async def _rewrite_referrers(
    session: AsyncSession,
    space_id: str,
    renamed: SpaceFile,
    old_path: str,
    actor: str,
) -> None:
    files_result = await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    files = list(files_result.scalars().all())
    old_stem = stem_of(old_path)
    new_target = link_target_for_path(renamed.path, files)
    replacements = {
        old_path: renamed.path[:-3] if renamed.path.lower().endswith(".md") else renamed.path,
        old_path[:-3] if old_path.lower().endswith(".md") else old_path: new_target,
        old_stem: new_target,
    }
    parsed_old = parse_note(decode_note_bytes(renamed.raw_bytes))
    for alias in parsed_old.aliases:
        replacements[alias] = new_target

    space = await _lock_space(session, space_id)
    for row in files:
        if row.id == renamed.id:
            continue
        text = decode_note_bytes(row.raw_bytes)
        updated = replace_wikilink_targets(text, replacements)
        updated = _rewrite_markdown_links(updated, replacements)
        parsed = parse_note(updated)
        for rel_type in ("follows", "contradicts", "supports", "similar_to", "references", "related"):
            raw_vals = parsed.frontmatter.get(rel_type)
            if not isinstance(raw_vals, list):
                continue
            new_vals: list[str] = []
            changed = False
            for item in raw_vals:
                if not isinstance(item, str):
                    continue
                rewritten = replace_wikilink_targets(item, replacements)
                new_vals.append(rewritten)
                if rewritten != item:
                    changed = True
            if changed:
                updated = set_frontmatter_list(updated, rel_type, new_vals)
        if updated == text:
            continue
        raw = encode_note_text(updated)
        parent = row.rev
        row.rev = parent + 1
        row.raw_bytes = raw
        row.byte_size = len(raw)
        row.content_sha256 = sha256_hex(raw)
        row.updated_by = actor
        row.updated_at = _now()
        await session.flush()
        await _append_revision(session, row, actor=actor, parent_rev=parent)
        await _emit(
            session,
            space,
            file_id=row.id,
            rev=row.rev,
            event_type="upsert",
            path=row.path,
            content_sha256=row.content_sha256,
            actor=actor,
        )
        await reindex_file(session, row)
        await replace_file_embeddings(session, row)


async def rename_file(
    session: AsyncSession,
    space_id: str,
    file_id: str,
    new_path: str,
    *,
    actor: str = "user",
) -> SpaceFile:
    space = await _lock_space(session, space_id)
    row = await get_file(session, space_id, file_id)
    new_path = normalize_space_path(new_path)
    if await _path_taken(session, space_id, new_path, exclude_id=row.id):
        raise ConflictError("path already exists in this space")
    old_path = row.path
    if old_path == new_path:
        return row
    parent = row.rev
    row.path = new_path
    row.rev = parent + 1
    row.updated_by = actor
    row.updated_at = _now()
    await session.flush()
    await _append_revision(session, row, actor=actor, parent_rev=parent)
    await _emit(
        session,
        space,
        file_id=row.id,
        rev=row.rev,
        event_type="rename",
        path=row.path,
        prev_path=old_path,
        content_sha256=row.content_sha256,
        actor=actor,
    )
    await _rewrite_referrers(session, space_id, row, old_path, actor)
    await reindex_file(session, row)
    await replace_file_embeddings(session, row)
    await reresolve_space(session, space_id)
    return row


async def set_pinned(
    session: AsyncSession, file_id: str, user_id: int, pinned: bool
) -> SpaceFile:
    row = await get_owned_file(session, file_id, user_id)
    row.pinned = pinned
    await session.flush()
    return row


async def set_color(
    session: AsyncSession, file_id: str, user_id: int, color: int | None
) -> SpaceFile:
    if color is not None and not 0 <= color <= 359:
        raise ValidationError("color must be an integer hue from 0 to 359")
    row = await get_owned_file(session, file_id, user_id)
    row.color = color
    await session.flush()
    return row


def _tag_needle(tag: str) -> str:
    name = tag.strip().lstrip("#")
    if not name:
        raise ValidationError("tag is required")
    return name.lower()


async def list_owned_tags(
    session: AsyncSession, user_id: int, space_id: str | None = None
) -> list[dict]:
    stmt = (
        select(func.min(NoteTag.tag), func.count(func.distinct(NoteTag.file_id)))
        .join(Space, Space.id == NoteTag.space_id)
        .where(Space.user_id == user_id)
        .group_by(NoteTag.tag_lower)
        .order_by(func.min(NoteTag.tag))
    )
    if space_id:
        await get_owned_space(session, space_id, user_id)
        stmt = stmt.where(NoteTag.space_id == space_id)
    rows = (await session.execute(stmt)).all()
    return [{"tag": tag, "count": count} for tag, count in rows]


async def list_tags_for_spaces(
    session: AsyncSession, space_ids: list[str], *, limit: int = 100
) -> list[str]:
    if not space_ids:
        return []
    stmt = (
        select(func.min(NoteTag.tag), func.count(func.distinct(NoteTag.file_id)))
        .where(NoteTag.space_id.in_(space_ids))
        .group_by(NoteTag.tag_lower)
        .order_by(
            func.count(func.distinct(NoteTag.file_id)).desc(),
            func.min(NoteTag.tag),
        )
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [tag for tag, _count in rows]


def _frontmatter_tag_rewrite(tag: str, old_lower: str, new_name: str | None) -> str | None:
    low = tag.lower()
    if new_name is None:
        return None if low == old_lower else tag
    if low == old_lower:
        return new_name
    if low.startswith(old_lower + "/"):
        return new_name + tag[len(old_lower) :]
    return tag


def _rewrite_frontmatter_tag(text: str, old_lower: str, new_name: str | None) -> str | None:
    inner, _body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    key = "tags" if "tags" in meta else "tag" if "tag" in meta else None
    if key is None:
        return None
    current = _tags_from_fm(meta)
    rewritten: list[str] = []
    seen: set[str] = set()
    changed = False
    for tag in current:
        name = _frontmatter_tag_rewrite(tag, old_lower, new_name)
        if name != tag:
            changed = True
        if name is None:
            continue
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)
        rewritten.append(name)
    if not changed:
        return None
    if not rewritten:
        return remove_frontmatter_key(text, key)
    return set_frontmatter_list(text, key, rewritten)


def _rewrite_note_tag(text: str, old_lower: str, new_name: str | None) -> str:
    updated = _rewrite_frontmatter_tag(text, old_lower, new_name)
    return rewrite_inline_tag(updated if updated is not None else text, old_lower, new_name)


async def _files_with_tag(
    session: AsyncSession,
    user_id: int,
    tag: str,
    space_id: str | None,
    *,
    nested: bool = False,
) -> list[SpaceFile]:
    needle = _tag_needle(tag)
    tag_match = (
        or_(NoteTag.tag_lower == needle, NoteTag.tag_lower.startswith(needle + "/"))
        if nested
        else NoteTag.tag_lower == needle
    )
    stmt = (
        select(SpaceFile)
        .join(NoteTag, NoteTag.file_id == SpaceFile.id)
        .join(Space, Space.id == SpaceFile.space_id)
        .where(Space.user_id == user_id, tag_match)
        .distinct()
    )
    if space_id:
        await get_owned_space(session, space_id, user_id)
        stmt = stmt.where(SpaceFile.space_id == space_id)
    return list((await session.execute(stmt)).scalars().all())


async def rename_owned_tag(
    session: AsyncSession,
    user_id: int,
    tag: str,
    new_name: str,
    space_id: str | None = None,
) -> dict:
    new_name = new_name.strip().lstrip("#")
    if not new_name:
        raise ValidationError("name is required")
    old_lower = _tag_needle(tag)
    for row in await _files_with_tag(session, user_id, tag, space_id, nested=True):
        current = decode_note_bytes(row.raw_bytes)
        updated = _rewrite_note_tag(current, old_lower, new_name)
        if updated == current:
            continue
        await put_file(
            session,
            row.space_id,
            row.path,
            encode_note_text(updated),
            file_id=row.id,
        )
    tags = await list_owned_tags(session, user_id, space_id)
    for item in tags:
        if item["tag"].lower() == new_name.lower():
            return item
    return {"tag": new_name, "count": 0}


async def delete_owned_tag(
    session: AsyncSession, user_id: int, tag: str, space_id: str | None = None
) -> None:
    old_lower = _tag_needle(tag)
    for row in await _files_with_tag(session, user_id, tag, space_id):
        current = decode_note_bytes(row.raw_bytes)
        updated = _rewrite_note_tag(current, old_lower, None)
        if updated == current:
            continue
        await put_file(
            session,
            row.space_id,
            row.path,
            encode_note_text(updated),
            file_id=row.id,
        )


async def delete_file(
    session: AsyncSession,
    space_id: str,
    file_id: str,
    *,
    actor: str = "user",
) -> None:
    space = await _lock_space(session, space_id)
    row = await get_file(session, space_id, file_id)
    await session.execute(delete(FileSuggestion).where(FileSuggestion.file_id == file_id))
    await session.execute(delete(NoteEmbedding).where(NoteEmbedding.file_id == file_id))
    await unlink_deleted_file(session, space_id, file_id)
    await _emit(
        session,
        space,
        file_id=row.id,
        rev=row.rev,
        event_type="delete",
        path=row.path,
        content_sha256=row.content_sha256,
        actor=actor,
    )
    await session.delete(row)
    await session.flush()
    await reresolve_space(session, space_id)


async def append_note(
    session: AsyncSession,
    space_id: str,
    after_file_id: str,
    path: str,
    raw: bytes | None = None,
    *,
    file_id: str | None = None,
    actor: str = "user",
) -> SpaceFile:
    """Create a new note that follows `after_file_id`.

    `follows: ["[[X]]"]` on the new note means it comes after X.
    """
    original = await get_file(session, space_id, after_file_id)
    files_result = await session.execute(select(SpaceFile).where(SpaceFile.space_id == space_id))
    files = list(files_result.scalars().all())
    target = link_target_for_path(original.path, files)
    text = decode_note_bytes(raw) if raw is not None else ""
    patched = append_frontmatter_list_value(text, "follows", f"[[{target}]]")
    return await put_file(
        session,
        space_id,
        path,
        encode_note_text(patched),
        file_id=file_id,
        actor=actor,
    )


def reject_frontmatter_content(content: str) -> None:
    if content_has_frontmatter(content):
        raise ValidationError(
            "content must be the Markdown body only; put tags in tags and connections in relationships"
        )


def _clean_tag(tag: str) -> str:
    name = tag.strip().lstrip("#")
    if not name:
        raise ValidationError("tag is required")
    return name


def _frontmatter_tag_key(text: str) -> str:
    inner, _body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    if "tags" in meta:
        return "tags"
    if "tag" in meta:
        return "tag"
    return "tags"


def add_note_tags(text: str, tags: list[str]) -> str:
    current = _tags_from_fm(load_frontmatter(split_frontmatter(text)[0]))
    seen = {item.lower() for item in current}
    for tag in tags:
        name = _clean_tag(tag)
        if name.lower() not in seen:
            current.append(name)
            seen.add(name.lower())
    if not tags:
        return text
    return set_frontmatter_list(text, _frontmatter_tag_key(text), current)


def remove_note_tag(text: str, tag: str) -> str:
    return _rewrite_note_tag(text, _tag_needle(tag), None)


async def _relationship_link(session: AsyncSession, space_id: str, note_id: str) -> str:
    target = await get_file(session, space_id, note_id)
    files = await list_files(session, space_id)
    return f"[[{link_target_for_path(target.path, files)}]]"


async def add_note_relationship(
    session: AsyncSession, space_id: str, text: str, rel_type: str, note_id: str
) -> str:
    if rel_type not in RELATIONSHIP_TYPES:
        raise ValidationError("unknown relationship type")
    link = await _relationship_link(session, space_id, note_id)
    return append_frontmatter_list_value(text, rel_type, link)


async def remove_note_relationship(
    session: AsyncSession, space_id: str, text: str, rel_type: str, note_id: str
) -> str:
    if rel_type not in RELATIONSHIP_TYPES:
        raise ValidationError("unknown relationship type")
    files, aliases = await _space_catalog(session, space_id)
    parsed = parse_note(text)
    kept: list[str] = []
    removed = False
    for rel in parsed.relationships:
        if rel.rel_type != rel_type:
            continue
        target_id = resolve_target(rel.link_target, files, aliases)
        if target_id == note_id:
            removed = True
            continue
        kept.append(rel.raw_target)
    if not removed:
        return text
    if not kept:
        return remove_frontmatter_key(text, rel_type)
    return set_frontmatter_list(text, rel_type, kept)


async def apply_note_meta(
    session: AsyncSession,
    space_id: str,
    text: str,
    *,
    tags: list[str] | None = None,
    relationships: list[dict] | None = None,
) -> str:
    if tags:
        text = add_note_tags(text, tags)
    for rel in relationships or []:
        rel_type = str(rel.get("type") or "")
        note_id = str(rel.get("note_id") or "")
        if not note_id:
            raise ValidationError("relationship note_id is required")
        target = await get_file(session, space_id, note_id)
        if target.space_id != space_id:
            raise ValidationError("relationship target must be in the same space")
        text = await add_note_relationship(session, space_id, text, rel_type, note_id)
    return text


async def patch_note_meta(
    session: AsyncSession,
    space_id: str,
    file_id: str,
    *,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
    add_relationships: list[dict] | None = None,
    remove_relationships: list[dict] | None = None,
    actor: str = "user",
) -> SpaceFile:
    row = await get_file(session, space_id, file_id)
    text = decode_note_bytes(row.raw_bytes)
    updated = text
    if add_tags:
        updated = add_note_tags(updated, add_tags)
    for tag in remove_tags or []:
        updated = remove_note_tag(updated, tag)
    for rel in add_relationships or []:
        rel_type = str(rel.get("type") or "")
        note_id = str(rel.get("note_id") or "")
        if not note_id:
            raise ValidationError("relationship note_id is required")
        await get_file(session, space_id, note_id)
        updated = await add_note_relationship(session, space_id, updated, rel_type, note_id)
    for rel in remove_relationships or []:
        rel_type = str(rel.get("type") or "")
        note_id = str(rel.get("note_id") or "")
        if not note_id:
            raise ValidationError("relationship note_id is required")
        updated = await remove_note_relationship(
            session, space_id, updated, rel_type, note_id
        )
    if updated == text:
        return row
    return await put_file(
        session,
        space_id,
        row.path,
        encode_note_text(updated),
        file_id=row.id,
        actor=actor,
        base_sha256=row.content_sha256,
    )
