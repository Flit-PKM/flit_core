"""Lossless YAML frontmatter patches.

Never re-dumps the whole document. Only the targeted key is rewritten so key
order, quoting, comments, and line endings survive.
"""

from __future__ import annotations

import re

from service.vault_parse import _iter_unmasked_spans, split_frontmatter

_KEY_LINE = re.compile(r"^([A-Za-z0-9_/-]+)\s*:(.*)$")
_BLOCK_ITEM = re.compile(r"^(\s*)-\s+(.*)$")


def detect_newline(text: str) -> str:
    sample = text[1:] if text.startswith("\ufeff") else text
    return "\r\n" if "\r\n" in sample else "\n"


def _bom_and_rest(text: str) -> tuple[str, str]:
    if text.startswith("\ufeff"):
        return "\ufeff", text[1:]
    return "", text


def _quote_scalar(value: str) -> str:
    if value == "" or any(ch in value for ch in ":#{}[],&*?|>!%@`'\"\n") or value[:1] in "-?":
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if value.lower() in {"true", "false", "null", "yes", "no", "on", "off"}:
        return f'"{value}"'
    return value


def _format_flow_list(values: list[str]) -> str:
    return "[" + ", ".join(_quote_scalar(v) for v in values) + "]"


def _format_block_list(values: list[str], nl: str, indent: str = "  ") -> str:
    if not values:
        return "[]"
    return nl.join(f"{indent}- {_quote_scalar(v)}" for v in values)


def _split_keep_nl(inner: str, nl: str) -> list[str]:
    if inner == "":
        return []
    parts = inner.split(nl)
    return parts


def _find_key_span(lines: list[str], key: str) -> tuple[int, int, str] | None:
    """Return (start, end, style) covering the key line and any block-list items."""
    i = 0
    while i < len(lines):
        match = _KEY_LINE.match(lines[i])
        if match and match.group(1) == key:
            rest = match.group(2).strip()
            if rest.startswith("[") or rest != "":
                return i, i + 1, "flow" if rest.startswith("[") else "scalar"
            end = i + 1
            while end < len(lines) and _BLOCK_ITEM.match(lines[end]):
                end += 1
            return i, end, "block"
        i += 1
    return None


def _rebuild(bom: str, inner_lines: list[str], body: str, nl: str, had_fm: bool) -> str:
    inner = nl.join(inner_lines)
    if inner and not inner.endswith(nl) and inner_lines:
        pass
    fm = f"---{nl}{inner}{nl}---"
    if body:
        return f"{bom}{fm}{nl}{body}"
    return f"{bom}{fm}{nl}"


def _ensure_frontmatter(text: str) -> tuple[str, str, list[str], str, str, bool]:
    bom, rest = _bom_and_rest(text)
    inner, body, nl = split_frontmatter(text)
    if inner is None:
        return bom, rest, [], body if not body.startswith("\ufeff") else body[1:], nl, False
    # split_frontmatter may have reattached BOM onto body when original had BOM
    if body.startswith("\ufeff"):
        body = body[1:]
    lines = _split_keep_nl(inner, nl)
    if lines == [""]:
        lines = []
    return bom, rest, lines, body, nl, True


def set_frontmatter_list(text: str, key: str, values: list[str]) -> str:
    bom, _rest, lines, body, nl, had_fm = _ensure_frontmatter(text)
    span = _find_key_span(lines, key) if had_fm else None
    if span is None:
        new_lines = list(lines)
        if values:
            new_lines.append(f"{key}:")
            new_lines.extend(f"  - {_quote_scalar(v)}" for v in values)
        else:
            new_lines.append(f"{key}: []")
        return _rebuild(bom, new_lines, body, nl, True)

    start, end, style = span
    new_lines = lines[:start]
    if style == "flow":
        new_lines.append(f"{key}: {_format_flow_list(values)}")
    elif style == "scalar" and not values:
        new_lines.append(f"{key}: []")
    elif style == "scalar":
        new_lines.append(f"{key}:")
        new_lines.extend(f"  - {_quote_scalar(v)}" for v in values)
    else:
        indent = "  "
        if end > start + 1:
            item = _BLOCK_ITEM.match(lines[start + 1])
            if item:
                indent = item.group(1) or "  "
        if values:
            new_lines.append(f"{key}:")
            new_lines.extend(f"{indent}- {_quote_scalar(v)}" for v in values)
        else:
            new_lines.append(f"{key}: []")
    new_lines.extend(lines[end:])
    return _rebuild(bom, new_lines, body, nl, True)


def remove_frontmatter_key(text: str, key: str) -> str:
    inner, _body, _nl = split_frontmatter(text)
    if inner is None:
        return text
    bom, _rest, lines, body, nl, had_fm = _ensure_frontmatter(text)
    if not had_fm:
        return text
    span = _find_key_span(lines, key)
    if span is None:
        return text
    start, end, _style = span
    new_lines = lines[:start] + lines[end:]
    return _rebuild(bom, new_lines, body, nl, True)


def append_frontmatter_list_value(text: str, key: str, value: str) -> str:
    from service.vault_parse import load_frontmatter

    inner, _body, _nl = split_frontmatter(text)
    meta = load_frontmatter(inner)
    raw = meta.get(key)
    values: list[str] = []
    if isinstance(raw, str) and raw.strip():
        values = [raw.strip()]
    elif isinstance(raw, list):
        values = [item for item in raw if isinstance(item, str)]
    if value not in values:
        values.append(value)
    return set_frontmatter_list(text, key, values)


def _rewrite_wikilinks_in_chunk(chunk: str, lowered: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        bang = match.group(1) or ""
        inner = match.group(2)
        alias = None
        target = inner
        if "|" in inner:
            target, alias = inner.split("|", 1)
        sub = ""
        core = target
        if "#" in target:
            core, rest = target.split("#", 1)
            sub = "#" + rest
        key = core.strip()
        new = lowered.get(key.lower())
        if new is None and key.lower().endswith(".md"):
            new = lowered.get(key[:-3].lower())
        if new is None:
            return match.group(0)
        rebuilt = new + sub
        if alias is not None:
            rebuilt = f"{rebuilt}|{alias}"
        return f"{bang}[[{rebuilt}]]"

    return re.sub(r"(!)?\[\[([^\[\]]+?)\]\]", repl, chunk)


def replace_wikilink_targets(text: str, replacements: dict[str, str]) -> str:
    """Rewrite [[old...]] / ![[old...]] targets using a case-insensitive map of old->new.

    Fenced and inline code are left alone.
    """
    if not replacements:
        return text
    lowered = {k.lower(): v for k, v in replacements.items()}
    spans = _iter_unmasked_spans(text)
    if not spans:
        return text
    out: list[str] = []
    cursor = 0
    for start, end in spans:
        out.append(text[cursor:start])
        out.append(_rewrite_wikilinks_in_chunk(text[start:end], lowered))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)
