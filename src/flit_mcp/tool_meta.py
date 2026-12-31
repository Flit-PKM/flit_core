"""Shared MCP tool metadata for catalog and OpenAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE, READ_SCOPE
from flit_mcp.tool_access import MCP_APPLY_TOOL_NAMES, MCP_PROPOSE_TOOL_NAMES

ToolScope = Literal["read", "propose", "apply"]
ToolCategory = Literal["notes"]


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
        tags=("notes", "read", "search", "discovery", "graph"),
        short_description=(
            "Find notes by text, category, or relationship graph. "
            "Meaning-based search is not implemented yet."
        ),
        scopes="read",
        examples=(
            ToolExample(
                title="Snippet discovery",
                input={"query": "project alpha", "return_mode": "snippet", "limit": 20},
                output_summary="List of accepted note snippets with pending_count",
            ),
            ToolExample(
                title="Graph neighbors",
                input={"linked_to": 42, "max_depth": 2, "return_format": "flat"},
                output_summary="Flat graph nodes and edges from the starting note",
            ),
        ),
    ),
    "read": ToolMeta(
        category="notes",
        tags=("notes", "read"),
        short_description=(
            "Read accepted markdown, line_count, pending edits, categories, and relationships."
        ),
        scopes="read",
        examples=(
            ToolExample(
                title="Full accepted note",
                input={"note_id": 42},
                output_summary="markdown, version, pending_count, pending[], categories, relationships",
            ),
        ),
    ),
    "write": ToolMeta(
        category="notes",
        tags=("notes", "write", "create"),
        short_description="Create a note with accepted markdown; optional categories and relationships.",
        scopes="apply",
        examples=(
            ToolExample(
                title="Capture a note",
                input={
                    "title": "Meeting log",
                    "content": "## 2026-07-24\nInitial context",
                    "categories": ["work"],
                },
                output_summary="Created note read payload with id and markdown",
            ),
        ),
    ),
    "edit": ToolMeta(
        category="notes",
        tags=("notes", "propose", "edit"),
        short_description="Propose a single-line replace, delete, or insert_after on accepted markdown.",
        scopes="propose",
        examples=(
            ToolExample(
                title="Replace one line",
                input={
                    "note_id": 42,
                    "op": "replace",
                    "line": 3,
                    "expected": "old line",
                    "new_text": "new line",
                },
                output_summary="Pending edit slot plus bumped version and pending_count",
            ),
        ),
    ),
    "review": ToolMeta(
        category="notes",
        tags=("notes", "read", "apply", "review"),
        short_description="List pending line edits (read); accept/reject needs apply scope.",
        scopes="read",
        examples=(
            ToolExample(
                title="List pending",
                input={"note_id": 42, "action": "list"},
                output_summary="pending_count and edit slots",
            ),
            ToolExample(
                title="Accept all",
                input={"note_id": 42, "action": "accept"},
                output_summary="Updated accepted markdown after applying pending splices",
            ),
        ),
    ),
    "delete": ToolMeta(
        category="notes",
        tags=("notes", "apply", "delete"),
        short_description="Soft-delete an owned note and drop its pending edits.",
        scopes="apply",
    ),
}

TOOL_GROUP_ORDER: tuple[ToolCategory, ...] = ("notes",)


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