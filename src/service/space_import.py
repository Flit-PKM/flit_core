"""Import a Flit markdown-export ZIP into a space."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import BusinessLogicError
from service.space_files import put_file
from service.space_frontmatter import (
    remove_frontmatter_key,
    replace_wikilink_targets,
    set_frontmatter_list,
)
from service.space_parse import load_frontmatter, split_frontmatter

_ILLEGAL_FILENAME_CHARS = re.compile(r'[/\\:*?"<>|]')
_ID_SUFFIX = re.compile(r"_(\d+)$")
_RELATIONSHIPS_HEADER = re.compile(r"^## Relationships\s*$", re.MULTILINE)
_RELATIONSHIP_LINE = re.compile(r"^\*\*(.+?)\*\*:\s*\[\[(.+?)\]\]\s*$")

# Export labels vs frontmatter `follows`.
# `follows: ["[[X]]"]` on a note means this note comes after X.
# "Follows from [[X]]" on note A means A follows X.
# "Follows to [[Y]]" on note A means Y follows A.
EXPORT_FOLLOWS_FROM_MEANS_NOTE_FOLLOWS_TARGET = True
EXPORT_FOLLOWS_TO_MEANS_TARGET_FOLLOWS_NOTE = True

_LABEL_TO_TYPE = {
    "similar to": "similar_to",
    "contradicts": "contradicts",
    "references": "references",
    "related to": "related",
}
_SYMMETRIC_TYPES = frozenset({"similar_to", "related", "contradicts", "references"})


@dataclass
class _ExportNote:
    link_key: str
    text: str
    title: str
    categories: list[str]
    body_without_final_rels: str
    relationships: list[tuple[str, str]] = field(default_factory=list)
    new_stem: str = ""


def _clean_stem(link_key: str) -> str:
    stem = _ID_SUFFIX.sub("", link_key).strip() or link_key
    stem = _ILLEGAL_FILENAME_CHARS.sub("_", stem).rstrip(". ")
    return stem or "note"


def _unique_stem(stem: str, used_lower: set[str]) -> str:
    candidate = stem
    n = 2
    while candidate.lower() in used_lower:
        candidate = f"{stem} ({n})"
        n += 1
    used_lower.add(candidate.lower())
    return candidate


def _split_final_relationships(text: str) -> tuple[str, list[tuple[str, str]]]:
    matches = list(_RELATIONSHIPS_HEADER.finditer(text))
    if not matches:
        return text, []
    last = matches[-1]
    after = text[last.end() :]
    rels: list[tuple[str, str]] = []
    leftover_nonempty = False
    for line in after.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _RELATIONSHIP_LINE.match(stripped)
        if not match:
            leftover_nonempty = True
            break
        rels.append((match.group(1).strip(), match.group(2).strip()))
    if leftover_nonempty or not rels:
        return text, []
    body = text[: last.start()].rstrip("\r\n")
    if text.endswith("\n") or text.endswith("\r\n"):
        nl = "\r\n" if "\r\n" in text else "\n"
        body = body + nl
    return body, rels


def _extract_zip(data: bytes) -> list[tuple[str, str]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BusinessLogicError("unreadable input") from exc
    entries: list[tuple[str, str]] = []
    with zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or name.startswith("__MACOSX/") or name.endswith("/"):
                continue
            if "/" in name or not name.lower().endswith(".md"):
                raise BusinessLogicError("zip must contain only root .md")
            raw = zf.read(info)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BusinessLogicError("unreadable input") from exc
            entries.append((name[: -3] if name.lower().endswith(".md") else name, text))
    if not entries:
        raise BusinessLogicError("no markdown notes found")
    return entries


def _parse_export_note(link_key: str, text: str) -> _ExportNote:
    inner, body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    title = meta.get("title").strip() if isinstance(meta.get("title"), str) else ""
    cats_raw = meta.get("categories")
    categories: list[str] = []
    if isinstance(cats_raw, str) and cats_raw.strip():
        categories = [cats_raw.strip()]
    elif isinstance(cats_raw, list):
        categories = [c.strip() for c in cats_raw if isinstance(c, str) and c.strip()]
    body_wo, rels = _split_final_relationships(text)
    return _ExportNote(
        link_key=link_key,
        text=text,
        title=title,
        categories=categories,
        body_without_final_rels=body_wo,
        relationships=rels,
    )


def _rewrite_export_wikilinks(text: str, key_to_stem: dict[str, str]) -> str:
    replacements = dict(key_to_stem)
    for old, new in list(key_to_stem.items()):
        replacements[old + ".md"] = new
    return replace_wikilink_targets(text, replacements)


def _collect_edges(
    notes: list[_ExportNote], key_to_stem: dict[str, str]
) -> dict[str, dict[str, list[str]]]:
    """Return stem -> rel_type -> list of target stems (source side only)."""
    edges: dict[str, dict[str, set[str]]] = {n.new_stem: {} for n in notes}
    pending_symmetric: dict[tuple[str, str, str], None] = {}

    def add(source: str, rel_type: str, target: str) -> None:
        if source == target:
            return
        edges.setdefault(source, {}).setdefault(rel_type, set()).add(target)

    for note in notes:
        source_stem = note.new_stem
        for label, target_key in note.relationships:
            target_stem = key_to_stem.get(target_key)
            if target_stem is None:
                continue
            key = label.strip().lower()
            if key in ("follows from", "follows to", "follows on"):
                if key == "follows from" and EXPORT_FOLLOWS_FROM_MEANS_NOTE_FOLLOWS_TARGET:
                    add(source_stem, "follows", target_stem)
                elif key in ("follows to", "follows on") and EXPORT_FOLLOWS_TO_MEANS_TARGET_FOLLOWS_NOTE:
                    add(target_stem, "follows", source_stem)
                continue
            rel_type = _LABEL_TO_TYPE.get(key)
            if rel_type is None:
                continue
            if rel_type in _SYMMETRIC_TYPES:
                a, b = sorted((source_stem.lower(), target_stem.lower()))
                pending_symmetric[(rel_type, a, b)] = None
            else:
                add(source_stem, rel_type, target_stem)

    stem_by_lower = {n.new_stem.lower(): n.new_stem for n in notes}
    for rel_type, a_lower, b_lower in pending_symmetric:
        a = stem_by_lower[a_lower]
        b = stem_by_lower[b_lower]
        add(a, rel_type, b)

    return {
        stem: {rel: sorted(targets) for rel, targets in types.items()}
        for stem, types in edges.items()
    }


def _merge_tags(existing: object, categories: list[str]) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()

    def push(name: str) -> None:
        cleaned = name.strip().lstrip("#")
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        values.append(cleaned)

    if isinstance(existing, str):
        push(existing)
    elif isinstance(existing, list):
        for item in existing:
            if isinstance(item, str):
                push(item)
    for cat in categories:
        push(cat)
    return values


def build_imported_markdown(note: _ExportNote, key_to_stem: dict[str, str], edges: dict[str, list[str]]) -> str:
    text = _rewrite_export_wikilinks(note.body_without_final_rels, key_to_stem)
    inner, _body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    tags = _merge_tags(meta.get("tags"), note.categories)
    if tags:
        text = set_frontmatter_list(text, "tags", tags)
    if "categories" in meta:
        text = remove_frontmatter_key(text, "categories")
    if "status" in meta:
        text = remove_frontmatter_key(text, "status")
    for rel_type, targets in edges.items():
        values = [f"[[{target}]]" for target in targets]
        text = set_frontmatter_list(text, rel_type, values)
    return text


async def import_markdown_export_zip(
    session: AsyncSession,
    space_id: str,
    data: bytes,
    *,
    actor: str = "user",
) -> list[str]:
    entries = _extract_zip(data)
    notes = [_parse_export_note(key, text) for key, text in entries]
    used: set[str] = set()
    key_to_stem: dict[str, str] = {}
    for note in sorted(notes, key=lambda n: n.link_key.lower()):
        note.new_stem = _unique_stem(_clean_stem(note.link_key), used)
        key_to_stem[note.link_key] = note.new_stem

    collected = _collect_edges(notes, key_to_stem)
    file_ids: list[str] = []
    for note in notes:
        markdown = build_imported_markdown(note, key_to_stem, collected.get(note.new_stem, {}))
        row = await put_file(
            session,
            space_id,
            f"{note.new_stem}.md",
            markdown.encode("utf-8"),
            actor=actor,
        )
        file_ids.append(row.id)
    return file_ids
