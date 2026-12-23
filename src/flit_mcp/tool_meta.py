"""MCP v2 tool metadata for catalog and OpenAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ToolScope = Literal["notes:read", "notes:propose", "notes:apply"]
ToolCategory = Literal["notes", "discovery"]


@dataclass(frozen=True)
class ToolExample:
    title: str
    input: dict[str, Any]
    output_summary: str


@dataclass(frozen=True)
class ToolMeta:
    category: ToolCategory
    tags: tuple[str, ...]
    short_description: str
    scopes: ToolScope
    examples: tuple[ToolExample, ...] = field(default_factory=tuple)


TOOL_META: dict[str, ToolMeta] = {
    "search": ToolMeta(
        category="notes",
        tags=("read", "search"),
        short_description="List or search notes; snippets only.",
        scopes="notes:read",
    ),
    "read": ToolMeta(
        category="notes",
        tags=("read",),
        short_description="Read one note markdown body and optional includes.",
        scopes="notes:read",
    ),
    "write": ToolMeta(
        category="notes",
        tags=("write", "propose"),
        short_description="Propose or apply markdown edits.",
        scopes="notes:propose",
    ),
    "comment": ToolMeta(
        category="notes",
        tags=("comment",),
        short_description="Add or resolve anchored comments.",
        scopes="notes:propose",
    ),
    "changes": ToolMeta(
        category="discovery",
        tags=("read", "events"),
        short_description="Event feed cursor for catch-up.",
        scopes="notes:read",
    ),
    "review": ToolMeta(
        category="discovery",
        tags=("read", "proposals"),
        short_description="List proposal outcomes for learning.",
        scopes="notes:read",
    ),
}


def tool_scope_for(name: str) -> list[str]:
    meta = TOOL_META.get(name)
    if not meta:
        return ["notes:read"]
    return [meta.scopes]


def build_tool_groups(tool_names: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for name in tool_names:
        meta = TOOL_META.get(name)
        cat = meta.category if meta else "notes"
        groups.setdefault(cat, []).append(name)
    return groups


def search_tool_metas(
    query: str,
    *,
    limit: int = 10,
    allow_write: bool = True,
    descriptions: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    del allow_write, descriptions
    q = query.lower()
    hits: list[tuple[int, str]] = []
    for name, meta in TOOL_META.items():
        text = f"{name} {meta.short_description} {' '.join(meta.tags)}"
        if not q or q in text.lower():
            hits.append((0, name))
    return [
        {
            "name": name,
            "category": TOOL_META[name].category,
            "tags": list(TOOL_META[name].tags),
            "short_description": TOOL_META[name].short_description,
            "scopes": tool_scope_for(name),
        }
        for _, name in hits[:limit]
    ]