"""Parse and compose v2 note bodies (YAML frontmatter + markdown)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from exceptions import ValidationError

_FRONTMATTER_BOUNDARY = re.compile(r"^---\s*$", re.MULTILINE)
_H1 = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)

VALID_STATUSES = frozenset({"draft", "review", "done", "archived"})


@dataclass
class ParsedNoteBody:
    frontmatter: dict[str, Any]
    markdown_body: str
    title: str
    status: str
    notebook: str | None
    tags: list[str] = field(default_factory=list)
    raw_body: str = ""


def _default_frontmatter() -> dict[str, Any]:
    return {"status": "draft", "tags": []}


def parse_note_body(body: str) -> ParsedNoteBody:
    text = body if body.endswith("\n") else body + "\n"
    fm: dict[str, Any] = _default_frontmatter()
    md = text
    fm_match = _FRONTMATTER_BOUNDARY.search(text)
    if fm_match:
        second = _FRONTMATTER_BOUNDARY.search(text, fm_match.end())
        if second:
            block = text[fm_match.end() : second.start()]
            md = text[second.end() :]
            loaded = yaml.safe_load(block) or {}
            if not isinstance(loaded, dict):
                raise ValidationError("Frontmatter must be a YAML mapping")
            fm.update(loaded)

    status = str(fm.get("status") or "draft").lower()
    if status not in VALID_STATUSES:
        raise ValidationError(f"status must be one of: {', '.join(sorted(VALID_STATUSES))}")

    title_fm = fm.get("title")
    if isinstance(title_fm, str) and title_fm.strip():
        title = title_fm.strip()
    else:
        h1 = _H1.search(md)
        title = h1.group(1).strip() if h1 else "Untitled"

    notebook = fm.get("notebook")
    if notebook is not None:
        notebook = str(notebook).strip() or None

    tags_raw = fm.get("tags") or []
    tags: list[str] = []
    if isinstance(tags_raw, list):
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]

    return ParsedNoteBody(
        frontmatter=fm,
        markdown_body=md,
        title=title,
        status=status,
        notebook=notebook,
        tags=tags,
        raw_body=body,
    )


def compose_note_body(
    *,
    markdown_body: str,
    status: str = "draft",
    title: str | None = None,
    notebook: str | None = None,
    tags: list[str] | None = None,
    extra_frontmatter: dict[str, Any] | None = None,
) -> str:
    fm: dict[str, Any] = dict(extra_frontmatter or {})
    fm["status"] = status
    if title:
        fm["title"] = title
    if notebook:
        fm["notebook"] = notebook
    if tags:
        fm["tags"] = tags
    elif "tags" not in fm:
        fm["tags"] = []
    header = yaml.safe_dump(fm, sort_keys=False).strip()
    md = markdown_body.strip("\n")
    if md:
        return f"---\n{header}\n---\n{md}\n"
    return f"---\n{header}\n---\n"


def replace_note_tags(body: str, tags: list[str]) -> str:
    """Rewrite frontmatter tags, keeping the rest of the note body."""
    parsed = parse_note_body(body)
    extra = {
        key: value
        for key, value in parsed.frontmatter.items()
        if key not in {"status", "title", "notebook", "tags"}
    }
    return compose_note_body(
        markdown_body=parsed.markdown_body,
        status=parsed.status,
        title=parsed.title,
        notebook=parsed.notebook,
        tags=tags,
        extra_frontmatter=extra or None,
    )


def extract_search_text(body: str) -> tuple[str, str]:
    """Return (title, searchable text) from a note body."""
    parsed = parse_note_body(body)
    combined = f"{parsed.title} {parsed.markdown_body}"
    return parsed.title, combined