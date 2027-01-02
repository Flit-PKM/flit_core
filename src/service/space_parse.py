"""Parse Markdown notes into links, tags, relationships, and frontmatter.

Never mutates note text. Frontmatter is read with PyYAML; writes go through
the lossless patcher.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

RELATIONSHIP_TYPES = (
    "follows",
    "contradicts",
    "supports",
    "similar_to",
    "references",
    "related",
)

_WIKI_RE = re.compile(r"(!)?\[\[([^\[\]]+?)\]\]")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)]+)\)")
_BARE_URL_RE = re.compile(r"https?://[^\s<>\[\]()]+")
_HEADING_RE = re.compile(r"^#{1,6}(?:\s|$)")
_TAG_RE = re.compile(r"(?<![A-Za-z0-9_/#])#([A-Za-z0-9_/-]+)")
_HEX_COLOR_RE = re.compile(r"^[0-9A-Fa-f]{3}$|^[0-9A-Fa-f]{6}$|^[0-9A-Fa-f]{8}$")
_FENCE_RE = re.compile(r"^(```+|~~~+)")


@dataclass
class ParsedLink:
    link_kind: str
    raw_target: str
    subpath: str | None = None
    alias: str | None = None
    origin: str = "body"


@dataclass
class ParsedTag:
    tag: str
    origin: str


@dataclass
class ParsedRelationship:
    rel_type: str
    raw_target: str
    link_target: str
    subpath: str | None = None
    alias: str | None = None


@dataclass
class ParsedNote:
    frontmatter: dict
    body: str
    aliases: list[str] = field(default_factory=list)
    links: list[ParsedLink] = field(default_factory=list)
    tags: list[ParsedTag] = field(default_factory=list)
    relationships: list[ParsedRelationship] = field(default_factory=list)


def decode_note_bytes(raw: bytes) -> str:
    return raw.decode("utf-8")


def encode_note_text(text: str) -> bytes:
    return text.encode("utf-8")


def note_body(text: str) -> str:
    """Markdown body with frontmatter removed. BOM is stripped."""
    _inner, body, _nl = split_frontmatter(text)
    return body[1:] if body.startswith("\ufeff") else body


def body_start_line(text: str) -> int:
    """0-based index of the first body line in the full note text."""
    inner, body, _nl = split_frontmatter(text)
    if inner is None:
        return 0
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    raw_body = body[1:] if body.startswith("\ufeff") else body
    rest = text[len(bom) :]
    if raw_body and rest.endswith(raw_body):
        prefix = bom + rest[: len(rest) - len(raw_body)]
    else:
        prefix = text
    if prefix == "":
        return 0
    norm = prefix.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    if prefix.endswith("\n") or prefix.endswith("\r"):
        return max(0, len(lines) - 1)
    return len(lines)


def content_has_frontmatter(text: str) -> bool:
    inner, _body, _nl = split_frontmatter(text)
    return inner is not None


def split_frontmatter(text: str) -> tuple[str | None, str, str]:
    """Return (frontmatter inner text or None, body, newline). BOM stays on body/fm via caller."""
    bom = ""
    rest = text
    if rest.startswith("\ufeff"):
        bom = "\ufeff"
        rest = rest[1:]
    nl = "\r\n" if rest.startswith("---\r\n") or "\r\n" in rest[:8] else "\n"
    opener = f"---{nl}"
    if not rest.startswith(opener) and rest != "---" and not rest.startswith("---\n") and not rest.startswith("---\r\n"):
        if rest.startswith("---\n"):
            nl = "\n"
            opener = "---\n"
        elif rest.startswith("---\r\n"):
            nl = "\r\n"
            opener = "---\r\n"
        else:
            return None, text, "\r\n" if "\r\n" in text else "\n"
    if rest.startswith("---\r\n"):
        nl = "\r\n"
        opener = "---\r\n"
    elif rest.startswith("---\n"):
        nl = "\n"
        opener = "---\n"
    else:
        return None, text, "\r\n" if "\r\n" in text else "\n"

    after = rest[len(opener) :]
    closer = f"{nl}---"
    idx = after.find(closer)
    if idx == -1:
        if after.startswith("---"):
            inner = ""
            body = after[3:]
            if body.startswith("\r\n"):
                body = body[2:]
            elif body.startswith("\n"):
                body = body[1:]
            return inner, bom + body, nl
        return None, text, nl
    inner = after[:idx]
    body = after[idx + len(closer) :]
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]
    elif body.startswith("\r"):
        body = body[1:]
    return inner, bom + body if bom and not body.startswith("\ufeff") else body, nl


def load_frontmatter(inner: str | None) -> dict:
    if inner is None:
        return {}
    stripped = inner.strip()
    if not stripped:
        return {}
    try:
        data = yaml.safe_load(inner)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_wikilink_inner(inner: str) -> tuple[str, str | None, str | None]:
    alias = None
    target = inner
    if "|" in inner:
        target, alias = inner.split("|", 1)
        alias = alias.strip() or None
    target = target.strip()
    subpath = None
    if "#" in target:
        target, sub = target.split("#", 1)
        target = target.strip()
        subpath = "#" + sub
    return target, subpath, alias


def _aliases_from_fm(meta: dict) -> list[str]:
    raw = meta.get("aliases", meta.get("alias"))
    if raw is None:
        return []
    if isinstance(raw, str):
        name = raw.strip()
        return [name] if name else []
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _tags_from_fm(meta: dict) -> list[str]:
    raw = meta.get("tags", meta.get("tag"))
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip().lstrip("#") for p in re.split(r"[,\s]+", raw) if p.strip()]
        return [p for p in parts if p]
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if isinstance(item, str):
                name = item.strip().lstrip("#")
                if name:
                    out.append(name)
        return out
    return []


def _wikilink_values(raw: object) -> list[str]:
    values: list[str] = []
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list):
        values = [item for item in raw if isinstance(item, str)]
    found: list[str] = []
    for value in values:
        match = _WIKI_RE.fullmatch(value.strip())
        if match and not match.group(1):
            found.append(value.strip())
    return found


def _iter_unmasked_spans(text: str) -> list[tuple[int, int]]:
    """Byte/char spans of text that are not fenced or inline code."""
    spans: list[tuple[int, int]] = []
    i = 0
    n = len(text)
    fence: str | None = None
    line_start = 0
    while i < n:
        if text.startswith("\r\n", i):
            line = text[line_start:i]
            i += 2
            next_start = i
        elif text[i] == "\n":
            line = text[line_start:i]
            i += 1
            next_start = i
        else:
            i += 1
            if i < n:
                continue
            line = text[line_start:i]
            next_start = i
        stripped = line.lstrip(" \t")
        fence_match = _FENCE_RE.match(stripped)
        if fence is None and fence_match:
            fence = fence_match.group(1)[0] * 3
        elif fence is not None and fence_match and stripped.startswith(fence[0] * 3):
            fence = None
        elif fence is None:
            spans.append((line_start, line_start + len(line)))
        line_start = next_start
        if i >= n and line_start < n:
            break
    return _split_inline_code(text, spans)


def _split_inline_code(text: str, line_spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for start, end in line_spans:
        i = start
        while i < end:
            tick = text.find("`", i, end)
            if tick == -1:
                out.append((i, end))
                break
            if tick > i:
                out.append((i, tick))
            close = text.find("`", tick + 1, end)
            if close == -1:
                break
            i = close + 1
        else:
            continue
    return out


def _is_heading_line(line: str) -> bool:
    return bool(_HEADING_RE.match(line.lstrip(" \t")))


def parse_note(text: str) -> ParsedNote:
    inner, body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    parsed = ParsedNote(frontmatter=meta, body=body, aliases=_aliases_from_fm(meta))

    seen_tags: set[tuple[str, str]] = set()
    for tag in _tags_from_fm(meta):
        key = (tag.lower(), "frontmatter")
        if key not in seen_tags:
            seen_tags.add(key)
            parsed.tags.append(ParsedTag(tag=tag, origin="frontmatter"))

    for rel_type in RELATIONSHIP_TYPES:
        if rel_type not in meta:
            continue
        for raw in _wikilink_values(meta.get(rel_type)):
            inner_link = raw[2:-2]
            target, subpath, alias = parse_wikilink_inner(inner_link)
            parsed.relationships.append(
                ParsedRelationship(
                    rel_type=rel_type,
                    raw_target=raw,
                    link_target=target,
                    subpath=subpath,
                    alias=alias,
                )
            )
            parsed.links.append(
                ParsedLink(
                    link_kind="wikilink",
                    raw_target=target,
                    subpath=subpath,
                    alias=alias,
                    origin="frontmatter",
                )
            )

    scan = body
    # Keep original body offsets relative to body; skip BOM for scanning.
    scan_body = scan[1:] if scan.startswith("\ufeff") else scan
    occupied: list[tuple[int, int]] = []

    for start, end in _iter_unmasked_spans(scan_body):
        chunk = scan_body[start:end]
        line = chunk
        heading = _is_heading_line(line)

        for match in _WIKI_RE.finditer(chunk):
            embed = bool(match.group(1))
            target, subpath, alias = parse_wikilink_inner(match.group(2))
            parsed.links.append(
                ParsedLink(
                    link_kind="embed" if embed else "wikilink",
                    raw_target=target,
                    subpath=subpath,
                    alias=alias,
                    origin="body",
                )
            )
            occupied.append((start + match.start(), start + match.end()))

        for match in _MD_LINK_RE.finditer(chunk):
            dest = match.group(2).strip()
            if dest.startswith("<") and dest.endswith(">"):
                dest = dest[1:-1]
            kind = "external_url" if dest.lower().startswith(("http://", "https://")) else "markdown"
            subpath = None
            raw_target = dest
            if kind == "markdown" and "#" in dest:
                raw_target, sub = dest.split("#", 1)
                subpath = "#" + sub
            parsed.links.append(
                ParsedLink(
                    link_kind=kind,
                    raw_target=raw_target,
                    subpath=subpath,
                    origin="body",
                )
            )
            occupied.append((start + match.start(), start + match.end()))

        for match in _BARE_URL_RE.finditer(chunk):
            abs_start = start + match.start()
            abs_end = start + match.end()
            if any(a <= abs_start < b for a, b in occupied):
                continue
            url = match.group(0).rstrip(".,;:!?")
            parsed.links.append(
                ParsedLink(
                    link_kind="external_url",
                    raw_target=url,
                    origin="body",
                )
            )

        if heading:
            continue
        for match in _TAG_RE.finditer(chunk):
            name = match.group(1)
            if not _is_inline_tag_name(name):
                continue
            abs_start = start + match.start()
            if any(a <= abs_start < b for a, b in occupied):
                continue
            # URL fragments: skip if the match sits inside a URL we already saw,
            # or if preceded by a non-space path character (handled by lookbehind).
            key = (name.lower(), "inline")
            if key not in seen_tags:
                seen_tags.add(key)
                parsed.tags.append(ParsedTag(tag=name, origin="inline"))

    return parsed


def _is_inline_tag_name(name: str) -> bool:
    return not _HEX_COLOR_RE.fullmatch(name) and not name.isdigit()


def _iter_inline_tags(scan_body: str) -> list[tuple[int, int, str]]:
    """Inline #tag spans in body text, using the same skip rules as parse_note."""
    found: list[tuple[int, int, str]] = []
    occupied: list[tuple[int, int]] = []
    for start, end in _iter_unmasked_spans(scan_body):
        chunk = scan_body[start:end]
        heading = _is_heading_line(chunk)
        for match in _WIKI_RE.finditer(chunk):
            occupied.append((start + match.start(), start + match.end()))
        for match in _MD_LINK_RE.finditer(chunk):
            occupied.append((start + match.start(), start + match.end()))
        if heading:
            continue
        for match in _TAG_RE.finditer(chunk):
            name = match.group(1)
            if not _is_inline_tag_name(name):
                continue
            abs_start = start + match.start()
            if any(a <= abs_start < b for a, b in occupied):
                continue
            found.append((abs_start, start + match.end(), name))
    return found


def _renamed_tag(name: str, old_lower: str, new_name: str) -> str | None:
    low = name.lower()
    if low == old_lower:
        return new_name
    prefix = old_lower + "/"
    if low.startswith(prefix):
        return new_name + name[len(old_lower) :]
    return None


def rewrite_inline_tag(text: str, old_lower: str, new_name: str | None) -> str:
    """Rewrite inline #tags in the note body. Frontmatter is left unchanged.

    Rename maps #tag and nested #tag/child. Delete turns #tag into plain tag.
    Code, inline code, links/URLs, and heading lines are left alone.
    """
    inner, body, _nl = split_frontmatter(text)
    raw_body = body[1:] if body.startswith("\ufeff") else body
    if inner is None:
        prefix = "\ufeff" if text.startswith("\ufeff") else ""
        scan = raw_body
    elif raw_body and text.endswith(raw_body):
        prefix, scan = text[: len(text) - len(raw_body)], raw_body
    elif not raw_body:
        prefix, scan = text, ""
    else:
        prefix, scan = "", text

    matches = _iter_inline_tags(scan)
    if not matches:
        return text
    out: list[str] = []
    cursor = 0
    changed = False
    for start, end, name in matches:
        if new_name is None:
            if name.lower() != old_lower:
                continue
            replacement = name
        else:
            renamed = _renamed_tag(name, old_lower, new_name)
            if renamed is None:
                continue
            replacement = "#" + renamed
        out.append(scan[cursor:start])
        out.append(replacement)
        cursor = end
        changed = True
    if not changed:
        return text
    out.append(scan[cursor:])
    return prefix + "".join(out)


def stem_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if name.lower().endswith(".md"):
        return name[:-3]
    return name


def folder_of(path: str) -> str:
    if "/" not in path:
        return ""
    return path.rsplit("/", 1)[0]
