"""Shared MCP tool metadata for catalog and OpenAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE, READ_SCOPE
from flit_mcp.tool_access import MCP_APPLY_TOOL_NAMES, MCP_PROPOSE_TOOL_NAMES

ToolScope = Literal["read", "propose", "apply"]
ToolCategory = Literal["vault"]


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
    "search": ToolMeta("vault", ("read", "search"), "Keyword search across the owner's vaults.", "read"),
    "read": ToolMeta("vault", ("read",), "Read a note by file_id or path.", "read"),
    "links": ToolMeta("vault", ("read", "links"), "Outgoing links, backlinks, and relationships.", "read"),
    "suggest_edit": ToolMeta("vault", ("propose",), "Propose a single-line edit.", "propose"),
    "review": ToolMeta("vault", ("read", "apply"), "List suggestions, or accept/reject with apply scope.", "read"),
    "create_note": ToolMeta("vault", ("apply",), "Create a note.", "apply"),
    "append_note": ToolMeta("vault", ("apply",), "Create a note that follows another.", "apply"),
}

TOOL_GROUP_ORDER: tuple[ToolCategory, ...] = ("vault",)


def build_tool_groups(tool_names: list[str] | None = None) -> dict[str, list[str]]:
    """Map category -> tool names present in tool_names (or all known meta)."""
    allowed = set(tool_names) if tool_names is not None else set(TOOL_META)
    groups: dict[str, list[str]] = {cat: [] for cat in TOOL_GROUP_ORDER}
    for name, meta in TOOL_META.items():
        if name in allowed:
            groups[meta.category].append(name)
    return {k: v for k, v in groups.items() if v}


def tool_scope_for(name: str) -> ToolScope:
    meta = TOOL_META.get(name)
    if meta:
        return meta.scopes
    if name in MCP_APPLY_TOOL_NAMES:
        return APPLY_SCOPE
    if name in MCP_PROPOSE_TOOL_NAMES:
        return PROPOSE_SCOPE
    return READ_SCOPE
