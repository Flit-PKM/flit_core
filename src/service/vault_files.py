"""Vault and Markdown file writes."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import ConflictError, NotFoundError, ValidationError
from models.vault import (
    FileRevision,
    FileSuggestion,
    NoteLink,
    NoteRelationship,
    NoteTag,
    SyncEvent,
    Vault,
    VaultFile,
)
from service.vault_frontmatter import (
    append_frontmatter_list_value,
    remove_frontmatter_key,
    replace_wikilink_targets,
    set_frontmatter_list,
)
from service.vault_index import reindex_file, reresolve_vault, unlink_deleted_file
from service.vault_parse import (
    _iter_unmasked_spans,
    _tags_from_fm,
    decode_note_bytes,
    encode_note_text,
    load_frontmatter,
    parse_note,
    split_frontmatter,
    stem_of,
)
from service.vault_ulid import new_ulid, normalize_ulid


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def normalize_vault_path(path: str) -> str:
    text = unicodedata.normalize("NFC", path.replace("\\", "/").strip())
    if not text or text.startswith("/") or text.startswith("./"):
        raise ValidationError("path must be a vault-relative POSIX path")
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValidationError("path must be a vault-relative POSIX path")
    if not text.lower().endswith(".md"):
        raise ValidationError("Flit stores .md notes only")
    return text


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def create_vault(
    session: AsyncSession,
    user_id: int,
    name: str,
    *,
    vault_id: str | None = None,
) -> Vault:
    vault = Vault(
        id=normalize_ulid(vault_id) if vault_id else new_ulid(),
        user_id=user_id,
        name=name,
        last_seq=0,
    )
    session.add(vault)
    await session.flush()
    return vault


async def get_vault(session: AsyncSession, vault_id: str) -> Vault:
    vault = await session.get(Vault, vault_id)
    if vault is None:
        raise NotFoundError("vault not found")
    return vault


async def get_owned_vault(session: AsyncSession, vault_id: str, user_id: int) -> Vault:
    vault = await get_vault(session, vault_id)
    if vault.user_id != user_id:
        raise NotFoundError("vault not found")
    return vault


async def list_vaults(session: AsyncSession, user_id: int) -> list[Vault]:
    result = await session.execute(
        select(Vault).where(Vault.user_id == user_id).order_by(Vault.created_at, Vault.id)
    )
    return list(result.scalars().all())


async def default_vault(session: AsyncSession, user_id: int) -> Vault:
    vaults = await list_vaults(session, user_id)
    if vaults:
        return vaults[0]
    return await create_vault(session, user_id, "Notes")


async def resolve_vault_ref(session: AsyncSession, user_id: int, vault: str | None) -> Vault:
    if not vault:
        return await default_vault(session, user_id)
    try:
        return await get_owned_vault(session, vault, user_id)
    except NotFoundError:
        pass
    matches = [row for row in await list_vaults(session, user_id) if row.name == vault]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValidationError("vault name is ambiguous")
    raise NotFoundError("vault not found")


async def rename_vault(session: AsyncSession, vault_id: str, user_id: int, name: str) -> Vault:
    vault = await get_owned_vault(session, vault_id, user_id)
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("name is required")
    vault.name = cleaned
    await session.flush()
    return vault


async def delete_vault(session: AsyncSession, vault_id: str, user_id: int) -> None:
    vault = await get_owned_vault(session, vault_id, user_id)
    file_ids_result = await session.execute(
        select(VaultFile.id).where(VaultFile.vault_id == vault.id)
    )
    file_ids = [row[0] for row in file_ids_result.all()]
    await session.execute(delete(FileSuggestion).where(FileSuggestion.vault_id == vault.id))
    await session.execute(delete(NoteTag).where(NoteTag.vault_id == vault.id))
    await session.execute(delete(NoteRelationship).where(NoteRelationship.vault_id == vault.id))
    await session.execute(delete(NoteLink).where(NoteLink.vault_id == vault.id))
    await session.execute(delete(SyncEvent).where(SyncEvent.vault_id == vault.id))
    if file_ids:
        await session.execute(delete(FileRevision).where(FileRevision.file_id.in_(file_ids)))
    await session.execute(delete(VaultFile).where(VaultFile.vault_id == vault.id))
    await session.delete(vault)
    await session.flush()


async def list_files(session: AsyncSession, vault_id: str) -> list[VaultFile]:
    result = await session.execute(
        select(VaultFile).where(VaultFile.vault_id == vault_id).order_by(VaultFile.path)
    )
    return list(result.scalars().all())


async def list_owned_files(
    session: AsyncSession,
    user_id: int,
    *,
    vault_id: str | None = None,
    tag: str | None = None,
    pinned: bool | None = None,
) -> list[VaultFile]:
    stmt = select(VaultFile).join(Vault, Vault.id == VaultFile.vault_id).where(Vault.user_id == user_id)
    if vault_id:
        await get_owned_vault(session, vault_id, user_id)
        stmt = stmt.where(VaultFile.vault_id == vault_id)
    if pinned is not None:
        stmt = stmt.where(VaultFile.pinned == pinned)
    if tag:
        needle = tag.lstrip("#").lower()
        stmt = stmt.join(NoteTag, NoteTag.file_id == VaultFile.id).where(
            or_(NoteTag.tag_lower == needle, NoteTag.tag_lower.startswith(needle + "/"))
        )
    result = await session.execute(
        stmt.order_by(VaultFile.pinned.desc(), VaultFile.updated_at.desc(), VaultFile.id).distinct()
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


async def get_file_by_path(session: AsyncSession, vault_id: str, path: str) -> VaultFile:
    path = normalize_vault_path(path)
    result = await session.execute(
        select(VaultFile).where(
            VaultFile.vault_id == vault_id,
            VaultFile.path_lower == path.lower(),
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError("file not found")
    return row


async def get_file(session: AsyncSession, vault_id: str, file_id: str) -> VaultFile:
    row = await session.get(VaultFile, file_id)
    if row is None or row.vault_id != vault_id:
        raise NotFoundError("file not found")
    return row


async def get_owned_file(session: AsyncSession, file_id: str, user_id: int) -> VaultFile:
    row = await session.get(VaultFile, file_id)
    if row is None:
        raise NotFoundError("file not found")
    await get_owned_vault(session, row.vault_id, user_id)
    return row


async def _path_taken(
    session: AsyncSession, vault_id: str, path: str, *, exclude_id: str | None = None
) -> bool:
    result = await session.execute(
        select(VaultFile.id).where(
            VaultFile.vault_id == vault_id,
            VaultFile.path_lower == path.lower(),
        )
    )
    found = result.scalar_one_or_none()
    if found is None:
        return False
    return exclude_id is None or found != exclude_id


async def _next_seq(session: AsyncSession, vault: Vault) -> int:
    vault.last_seq = int(vault.last_seq) + 1
    await session.flush()
    return int(vault.last_seq)


async def _emit(
    session: AsyncSession,
    vault: Vault,
    *,
    file_id: str,
    rev: int,
    event_type: str,
    path: str,
    content_sha256: str,
    actor: str,
    prev_path: str | None = None,
) -> None:
    seq = await _next_seq(session, vault)
    session.add(
        SyncEvent(
            vault_id=vault.id,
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
    row: VaultFile,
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


def link_target_for_path(path: str, files: list[VaultFile]) -> str:
    stem = stem_of(path)
    same = [f for f in files if stem_of(f.path).lower() == stem.lower()]
    if len(same) == 1:
        return stem
    if path.lower().endswith(".md"):
        return path[:-3]
    return path


async def put_file(
    session: AsyncSession,
    vault_id: str,
    path: str,
    raw: bytes,
    *,
    file_id: str | None = None,
    actor: str = "user",
    base_sha256: str | None = None,
) -> VaultFile:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("note must be UTF-8 Markdown") from exc

    vault = await get_vault(session, vault_id)
    path = normalize_vault_path(path)
    digest = sha256_hex(raw)
    now = _now()

    existing: VaultFile | None = None
    if file_id:
        file_id = normalize_ulid(file_id)
        existing = await session.get(VaultFile, file_id)
        if existing is not None and existing.vault_id != vault_id:
            raise ConflictError("file_id belongs to another vault")

    if existing is None:
        if await _path_taken(session, vault_id, path):
            raise ConflictError("path already exists in this vault")
        row = VaultFile(
            id=file_id or new_ulid(),
            vault_id=vault_id,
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
            vault,
            file_id=row.id,
            rev=row.rev,
            event_type="upsert",
            path=row.path,
            content_sha256=row.content_sha256,
            actor=actor,
        )
        await reindex_file(session, row)
        await reresolve_vault(session, vault_id)
        return row

    if existing.path != path:
        raise ValidationError("use rename_file to change path")
    if base_sha256 is not None and existing.content_sha256 != base_sha256:
        raise ConflictError("base_sha256 does not match current content")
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
        vault,
        file_id=existing.id,
        rev=existing.rev,
        event_type="upsert",
        path=existing.path,
        content_sha256=existing.content_sha256,
        actor=actor,
    )
    await reindex_file(session, existing)
    await reresolve_vault(session, vault_id)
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
    vault_id: str,
    renamed: VaultFile,
    old_path: str,
    actor: str,
) -> None:
    files_result = await session.execute(select(VaultFile).where(VaultFile.vault_id == vault_id))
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

    vault = await get_vault(session, vault_id)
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
            vault,
            file_id=row.id,
            rev=row.rev,
            event_type="upsert",
            path=row.path,
            content_sha256=row.content_sha256,
            actor=actor,
        )
        await reindex_file(session, row)


async def rename_file(
    session: AsyncSession,
    vault_id: str,
    file_id: str,
    new_path: str,
    *,
    actor: str = "user",
) -> VaultFile:
    vault = await get_vault(session, vault_id)
    row = await get_file(session, vault_id, file_id)
    new_path = normalize_vault_path(new_path)
    if await _path_taken(session, vault_id, new_path, exclude_id=row.id):
        raise ConflictError("path already exists in this vault")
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
        vault,
        file_id=row.id,
        rev=row.rev,
        event_type="rename",
        path=row.path,
        prev_path=old_path,
        content_sha256=row.content_sha256,
        actor=actor,
    )
    await _rewrite_referrers(session, vault_id, row, old_path, actor)
    await reindex_file(session, row)
    await reresolve_vault(session, vault_id)
    return row


async def set_pinned(
    session: AsyncSession, file_id: str, user_id: int, pinned: bool
) -> VaultFile:
    row = await get_owned_file(session, file_id, user_id)
    row.pinned = pinned
    await session.flush()
    return row


async def set_color(
    session: AsyncSession, file_id: str, user_id: int, color: int | None
) -> VaultFile:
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
    session: AsyncSession, user_id: int, vault_id: str | None = None
) -> list[dict]:
    stmt = (
        select(func.min(NoteTag.tag), func.count(func.distinct(NoteTag.file_id)))
        .join(Vault, Vault.id == NoteTag.vault_id)
        .where(Vault.user_id == user_id)
        .group_by(NoteTag.tag_lower)
        .order_by(func.min(NoteTag.tag))
    )
    if vault_id:
        await get_owned_vault(session, vault_id, user_id)
        stmt = stmt.where(NoteTag.vault_id == vault_id)
    rows = (await session.execute(stmt)).all()
    return [{"tag": tag, "count": count} for tag, count in rows]


def _rewrite_frontmatter_tag(text: str, old_lower: str, new_name: str | None) -> str | None:
    inner, _body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    key = "tags" if "tags" in meta else "tag" if "tag" in meta else None
    if key is None:
        return None
    current = _tags_from_fm(meta)
    if not any(tag.lower() == old_lower for tag in current):
        return None
    rewritten: list[str] = []
    seen: set[str] = set()
    for tag in current:
        name = new_name if tag.lower() == old_lower else tag
        if name is None:
            continue
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)
        rewritten.append(name)
    if not rewritten:
        return remove_frontmatter_key(text, key)
    return set_frontmatter_list(text, key, rewritten)


async def _files_with_tag(
    session: AsyncSession, user_id: int, tag: str, vault_id: str | None
) -> list[VaultFile]:
    needle = _tag_needle(tag)
    stmt = (
        select(VaultFile)
        .join(NoteTag, NoteTag.file_id == VaultFile.id)
        .join(Vault, Vault.id == VaultFile.vault_id)
        .where(Vault.user_id == user_id, NoteTag.tag_lower == needle)
        .distinct()
    )
    if vault_id:
        await get_owned_vault(session, vault_id, user_id)
        stmt = stmt.where(VaultFile.vault_id == vault_id)
    return list((await session.execute(stmt)).scalars().all())


async def rename_owned_tag(
    session: AsyncSession,
    user_id: int,
    tag: str,
    new_name: str,
    vault_id: str | None = None,
) -> dict:
    new_name = new_name.strip().lstrip("#")
    if not new_name:
        raise ValidationError("name is required")
    old_lower = _tag_needle(tag)
    for row in await _files_with_tag(session, user_id, tag, vault_id):
        updated = _rewrite_frontmatter_tag(decode_note_bytes(row.raw_bytes), old_lower, new_name)
        if updated is None:
            continue
        await put_file(
            session,
            row.vault_id,
            row.path,
            encode_note_text(updated),
            file_id=row.id,
        )
    tags = await list_owned_tags(session, user_id, vault_id)
    for item in tags:
        if item["tag"].lower() == new_name.lower():
            return item
    return {"tag": new_name, "count": 0}


async def delete_owned_tag(
    session: AsyncSession, user_id: int, tag: str, vault_id: str | None = None
) -> None:
    old_lower = _tag_needle(tag)
    for row in await _files_with_tag(session, user_id, tag, vault_id):
        updated = _rewrite_frontmatter_tag(decode_note_bytes(row.raw_bytes), old_lower, None)
        if updated is None:
            continue
        await put_file(
            session,
            row.vault_id,
            row.path,
            encode_note_text(updated),
            file_id=row.id,
        )


async def delete_file(
    session: AsyncSession,
    vault_id: str,
    file_id: str,
    *,
    actor: str = "user",
) -> None:
    vault = await get_vault(session, vault_id)
    row = await get_file(session, vault_id, file_id)
    await session.execute(delete(FileSuggestion).where(FileSuggestion.file_id == file_id))
    await unlink_deleted_file(session, vault_id, file_id)
    await _emit(
        session,
        vault,
        file_id=row.id,
        rev=row.rev,
        event_type="delete",
        path=row.path,
        content_sha256=row.content_sha256,
        actor=actor,
    )
    await session.delete(row)
    await session.flush()
    await reresolve_vault(session, vault_id)


async def append_note(
    session: AsyncSession,
    vault_id: str,
    after_file_id: str,
    path: str,
    raw: bytes | None = None,
    *,
    file_id: str | None = None,
    actor: str = "user",
) -> VaultFile:
    """Create a new note that follows `after_file_id`.

    `follows: ["[[X]]"]` on the new note means it comes after X.
    """
    original = await get_file(session, vault_id, after_file_id)
    files_result = await session.execute(select(VaultFile).where(VaultFile.vault_id == vault_id))
    files = list(files_result.scalars().all())
    target = link_target_for_path(original.path, files)
    text = decode_note_bytes(raw) if raw is not None else ""
    patched = append_frontmatter_list_value(text, "follows", f"[[{target}]]")
    return await put_file(
        session,
        vault_id,
        path,
        encode_note_text(patched),
        file_id=file_id,
        actor=actor,
    )
