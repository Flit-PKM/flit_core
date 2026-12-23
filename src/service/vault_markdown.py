"""Flit markdown ZIP export and import on the v2 note model."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

import yaml
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import BusinessLogicError, ConflictError
from logging_config import get_logger
from models.category import Category
from models.note import Note
from models.note_category import NoteCategory
from models.relationship import Relationship, RelationshipType
from schemas.relationship import RelationshipCreate
from schemas.v2.vault_markdown import VaultMarkdownImportResult
from service.note_markdown import compose_note_body, parse_note_body
from service.note_persistence import create_note_row
from service.relationship import create_relationship

logger = get_logger(__name__)

_ILLEGAL_FILENAME_CHARS = re.compile(r'[/\\:*?"<>|]')
_RELATIONSHIPS_HEADER = re.compile(r"^## Relationships\s*$", re.MULTILINE)
_RELATIONSHIP_LINE = re.compile(r"^\*\*(.+?)\*\*:\s*\[\[(.+?)\]\]\s*$")
_FRONTMATTER_BOUNDARY = re.compile(r"^---\s*$", re.MULTILINE)

_V1_STATUS = {"DRAFT": "draft", "PROCESSING": "review", "PUBLISHED": "done"}
_SYMMETRIC_TYPES = frozenset({RelationshipType.SIMILAR_TO, RelationshipType.RELATED_TO})

_LABEL_TO_EDGE: dict[str, tuple[RelationshipType, bool]] = {
    "follows to": (RelationshipType.FOLLOWS_ON, False),
    "follows on": (RelationshipType.FOLLOWS_ON, False),
    "follows from": (RelationshipType.FOLLOWS_ON, True),
    "similar to": (RelationshipType.SIMILAR_TO, False),
    "contradicts": (RelationshipType.CONTRADICTS, False),
    "references": (RelationshipType.REFERENCES, False),
    "related to": (RelationshipType.RELATED_TO, False),
}

_EXPORT_LABELS: dict[RelationshipType, tuple[str, str]] = {
    RelationshipType.FOLLOWS_ON: ("Follows to", "Follows from"),
    RelationshipType.SIMILAR_TO: ("Similar To", "Similar To"),
    RelationshipType.CONTRADICTS: ("Contradicts", "Contradicts"),
    RelationshipType.REFERENCES: ("References", "References"),
    RelationshipType.RELATED_TO: ("Related To", "Related To"),
}


@dataclass
class ParsedRelationship:
    label: str
    target_link_key: str


@dataclass
class ParsedNoteFile:
    link_key: str
    title: str
    markdown_body: str
    status: str
    notebook: str | None
    tags: list[str] = field(default_factory=list)
    extra_frontmatter: dict[str, Any] = field(default_factory=dict)
    relationships: list[ParsedRelationship] = field(default_factory=list)


def make_link_key(title: str, note_id: str) -> str:
    """Stable handle for filenames and wikilink targets."""
    normalized = " ".join(title.strip().split())
    sanitized = _ILLEGAL_FILENAME_CHARS.sub("_", normalized)
    sanitized = sanitized.rstrip(". ")
    if not sanitized:
        sanitized = "note"
    if len(sanitized) > 80:
        sanitized = sanitized[:80]
    sanitized = sanitized.rstrip(". ")
    if not sanitized:
        sanitized = "note"
    return f"{sanitized}_{note_id}"


def _format_instant(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_names(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        name = raw.strip()
        return [name] if name else []
    if isinstance(raw, list):
        names: list[str] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, str):
                continue
            name = item.strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
        return names
    return []


def _map_status(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return "draft"
    raw = value.strip()
    lower = raw.lower()
    if lower in {"draft", "review", "done", "archived"}:
        return lower
    return _V1_STATUS.get(raw.upper(), "draft")


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    fm_match = _FRONTMATTER_BOUNDARY.search(text)
    if fm_match and fm_match.start() == 0:
        second = _FRONTMATTER_BOUNDARY.search(text, fm_match.end())
        if second:
            loaded = yaml.safe_load(text[fm_match.end() : second.start()]) or {}
            meta = loaded if isinstance(loaded, dict) else {}
            return meta, text[second.end() :]
    return {}, text


def _split_relationships(remainder: str) -> tuple[str, list[ParsedRelationship]]:
    rel_header = _RELATIONSHIPS_HEADER.search(remainder)
    if not rel_header:
        return remainder, []
    body = remainder[: rel_header.start()]
    relationships: list[ParsedRelationship] = []
    for line in remainder[rel_header.end() :].splitlines():
        m = _RELATIONSHIP_LINE.match(line.strip())
        if not m:
            continue
        relationships.append(
            ParsedRelationship(label=m.group(1).strip(), target_link_key=m.group(2).strip())
        )
    return body, relationships


def parse_markdown_note_file(text: str, link_key: str) -> ParsedNoteFile:
    """Parse one note file: v2 frontmatter, or v1 title/categories/status."""
    meta, remainder = _split_frontmatter(text)
    markdown_body, relationships = _split_relationships(remainder)

    title = ""
    if isinstance(meta.get("title"), str):
        title = meta["title"].strip()
    if not title:
        title = link_key

    tags = _normalize_names(meta.get("tags"))
    for name in _normalize_names(
        meta.get("categories") if "categories" in meta else meta.get("ategories")
    ):
        if name not in tags:
            tags.append(name)

    notebook = meta.get("notebook")
    if notebook is not None:
        notebook = str(notebook).strip() or None

    extra = {
        key: value
        for key, value in meta.items()
        if key not in {"title", "status", "notebook", "tags", "categories", "created", "updated", "ategories"}
    }

    return ParsedNoteFile(
        link_key=link_key,
        title=title,
        markdown_body=markdown_body,
        status=_map_status(meta.get("status")),
        notebook=notebook,
        tags=tags,
        extra_frontmatter=extra,
        relationships=relationships,
    )


def _relationship_label(rel_type: RelationshipType, is_note_a: bool) -> str:
    labels = _EXPORT_LABELS[rel_type]
    return labels[0] if is_note_a else labels[1]


def render_note_markdown(
    note: Note,
    category_names: list[str],
    relationships: Iterable[tuple[str, str]],
) -> str:
    """Build one .md file: v2 frontmatter, body, optional relationships block."""
    try:
        parsed = parse_note_body(note.body)
        markdown_body, _ = _split_relationships(parsed.markdown_body)
        tags = list(parsed.tags)
        notebook = parsed.notebook
        status = parsed.status
        title = parsed.title
        extra = {
            key: value
            for key, value in parsed.frontmatter.items()
            if key not in {"title", "status", "notebook", "tags"}
        }
    except Exception:
        markdown_body, _ = _split_relationships(note.body)
        tags = []
        notebook = None
        status = "draft"
        title = note.title
        extra = {}

    for name in category_names:
        if name not in tags:
            tags.append(name)

    extra = dict(extra)
    extra["categories"] = category_names
    extra["created"] = _format_instant(note.created_at)
    extra["updated"] = _format_instant(note.updated_at)

    composed = compose_note_body(
        markdown_body=markdown_body,
        status=status,
        title=title,
        notebook=notebook,
        tags=tags,
        extra_frontmatter=extra,
    )
    rel_lines = list(relationships)
    if not rel_lines:
        return composed if composed.endswith("\n") else composed + "\n"
    parts = [composed.rstrip("\n"), "", "## Relationships"]
    for label, target_key in rel_lines:
        parts.append(f"**{label}**: [[{target_key}]]")
    return "\n".join(parts) + "\n"


def _zip_timestamp_name() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("flit-%Y%m%d_%H%M%S.zip")


def _is_ignored_zip_entry(name: str) -> bool:
    return name.startswith("__MACOSX/") or name == ".DS_Store" or name.endswith("/")


def _extract_zip_entries(data: bytes) -> list[tuple[str, str]]:
    """Return (link_key, text) for root .md files; validate archive layout."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BusinessLogicError("unreadable input") from exc

    entries: list[tuple[str, str]] = []
    with zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or _is_ignored_zip_entry(name):
                continue
            if "/" in name:
                raise BusinessLogicError("zip must contain only root .md")
            if not name.lower().endswith(".md"):
                raise BusinessLogicError("zip must contain only root .md")
            try:
                text = zf.read(info).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BusinessLogicError("unreadable input") from exc
            entries.append((name[:-3], text))

    if not entries:
        raise BusinessLogicError("no markdown notes found")
    entries.sort(key=lambda item: item[0])
    return entries


def _extract_single_file(data: bytes, filename: str | None) -> list[tuple[str, str]]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BusinessLogicError("unreadable input") from exc
    stem = "imported"
    if filename:
        base = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if base.lower().endswith(".md"):
            stem = base[:-3]
        elif "." in base:
            stem = base.rsplit(".", 1)[0]
        else:
            stem = base or stem
    return [(stem, text)]


def extract_note_files(
    data: bytes, *, filename: str | None = None
) -> list[tuple[str, str]]:
    if data[:2] == b"PK":
        return _extract_zip_entries(data)
    return _extract_single_file(data, filename)


def _note_is_archived(note: Note) -> bool:
    try:
        return parse_note_body(note.body).status == "archived"
    except Exception:
        return False


async def _load_export_notes(session: AsyncSession, user_id: int) -> list[Note]:
    result = await session.execute(
        select(Note).where(Note.user_id == user_id).order_by(Note.id)
    )
    return [n for n in result.scalars().all() if not _note_is_archived(n)]


async def _load_export_relationships(
    session: AsyncSession, note_ids: set[str]
) -> list[Relationship]:
    if not note_ids:
        return []
    result = await session.execute(
        select(Relationship).where(
            Relationship.is_deleted == False,
            or_(
                Relationship.note_a_id.in_(note_ids),
                Relationship.note_b_id.in_(note_ids),
            ),
        )
    )
    return [
        r
        for r in result.scalars().all()
        if r.note_a_id in note_ids and r.note_b_id in note_ids
    ]


async def _categories_by_note(
    session: AsyncSession, note_ids: Iterable[str]
) -> dict[str, list[str]]:
    ids = list(note_ids)
    if not ids:
        return {}
    result = await session.execute(
        select(NoteCategory.note_id, Category.name)
        .join(Category, Category.id == NoteCategory.category_id)
        .where(
            NoteCategory.note_id.in_(ids),
            NoteCategory.is_deleted == False,
            Category.is_deleted == False,
        )
        .order_by(Category.name)
    )
    out: dict[str, list[str]] = {}
    for note_id, name in result.all():
        out.setdefault(note_id, []).append(name)
    return out


async def export_vault_markdown(
    session: AsyncSession, user_id: int
) -> tuple[bytes, str]:
    notes = await _load_export_notes(session, user_id)
    if not notes:
        raise BusinessLogicError("no notes to export")

    note_ids = {n.id for n in notes}
    link_by_id = {n.id: make_link_key(n.title, n.id) for n in notes}
    categories_by_note = await _categories_by_note(session, note_ids)
    all_rels = await _load_export_relationships(session, note_ids)

    rel_lines_by_note: dict[str, list[tuple[str, str]]] = {nid: [] for nid in note_ids}
    for rel in all_rels:
        rel_lines_by_note[rel.note_a_id].append(
            (_relationship_label(rel.type, True), link_by_id[rel.note_b_id])
        )
        rel_lines_by_note[rel.note_b_id].append(
            (_relationship_label(rel.type, False), link_by_id[rel.note_a_id])
        )

    zip_name = _zip_timestamp_name()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for note in notes:
            link_key = link_by_id[note.id]
            md = render_note_markdown(
                note,
                categories_by_note.get(note.id, []),
                rel_lines_by_note.get(note.id, []),
            )
            zf.writestr(f"{link_key}.md", md.encode("utf-8"))

    logger.info("Vault markdown export: user_id=%s notes=%s", user_id, len(notes))
    return buf.getvalue(), zip_name


def _resolve_label(label: str) -> tuple[RelationshipType, bool] | None:
    key = label.strip().lower()
    if key in _LABEL_TO_EDGE:
        return _LABEL_TO_EDGE[key]
    try:
        return RelationshipType(label.strip().upper()), False
    except ValueError:
        return None


async def _active_relationship_exists(
    session: AsyncSession,
    note_a_id: str,
    note_b_id: str,
    rel_type: RelationshipType,
) -> bool:
    result = await session.execute(
        select(Relationship).where(
            Relationship.is_deleted == False,
            Relationship.type == rel_type,
            or_(
                (Relationship.note_a_id == note_a_id) & (Relationship.note_b_id == note_b_id),
                (Relationship.note_a_id == note_b_id) & (Relationship.note_b_id == note_a_id),
            ),
        )
    )
    rels = list(result.scalars().all())
    if rel_type in _SYMMETRIC_TYPES:
        return bool(rels)
    return any(r.note_a_id == note_a_id and r.note_b_id == note_b_id for r in rels)


def _stored_body_from_parsed(note_data: ParsedNoteFile) -> str:
    md = note_data.markdown_body.strip("\n")
    if not md:
        md = note_data.title
    return compose_note_body(
        markdown_body=md,
        status=note_data.status,
        title=note_data.title,
        notebook=note_data.notebook,
        tags=note_data.tags,
        extra_frontmatter=note_data.extra_frontmatter or None,
    )


async def import_vault_markdown(
    session: AsyncSession,
    user_id: int,
    data: bytes,
    *,
    filename: str | None = None,
) -> VaultMarkdownImportResult:
    file_entries = extract_note_files(data, filename=filename)
    parsed = [parse_markdown_note_file(text, link_key) for link_key, text in file_entries]
    if not parsed:
        raise BusinessLogicError("no markdown notes found")

    link_key_to_id: dict[str, str] = {}
    notes_imported = 0
    relationships_imported = 0
    relationships_skipped = 0

    for note_data in sorted(parsed, key=lambda p: p.link_key):
        note = await create_note_row(
            session,
            user_id=user_id,
            body=_stored_body_from_parsed(note_data),
            actor="user",
        )
        link_key_to_id[note_data.link_key] = note.id
        notes_imported += 1

    for note_data in parsed:
        current_id = link_key_to_id.get(note_data.link_key)
        if current_id is None:
            continue
        for rel_line in note_data.relationships:
            resolved = _resolve_label(rel_line.label)
            if resolved is None:
                relationships_skipped += 1
                continue
            rel_type, swap = resolved
            target_id = link_key_to_id.get(rel_line.target_link_key)
            if target_id is None or target_id == current_id:
                relationships_skipped += 1
                continue
            if swap:
                note_a_id, note_b_id = target_id, current_id
            else:
                note_a_id, note_b_id = current_id, target_id
            if await _active_relationship_exists(session, note_a_id, note_b_id, rel_type):
                relationships_skipped += 1
                continue
            try:
                await create_relationship(
                    session,
                    RelationshipCreate(note_a_id=note_a_id, note_b_id=note_b_id, type=rel_type),
                    user_id,
                )
            except ConflictError:
                relationships_skipped += 1
                continue
            relationships_imported += 1

    logger.info(
        "Vault markdown import: user_id=%s notes=%s rels=%s skipped=%s",
        user_id,
        notes_imported,
        relationships_imported,
        relationships_skipped,
    )
    return VaultMarkdownImportResult(
        notes_imported=notes_imported,
        relationships_imported=relationships_imported,
        relationships_skipped=relationships_skipped,
    )
