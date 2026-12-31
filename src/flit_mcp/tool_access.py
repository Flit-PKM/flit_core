"""MCP tool visibility by OAuth/API key scope tier."""

from __future__ import annotations

from flit_mcp.auth.contextvar import mcp_auth_ctx_var
from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE, scope_tier

MCP_PROPOSE_TOOL_NAMES: frozenset[str] = frozenset({"edit"})
MCP_APPLY_TOOL_NAMES: frozenset[str] = frozenset({"write", "delete"})
MCP_MUTATION_TOOL_NAMES: frozenset[str] = MCP_PROPOSE_TOOL_NAMES | MCP_APPLY_TOOL_NAMES

# Backward-compatible name for tests/docs that referred to "write tools".
MCP_WRITE_TOOL_NAMES = MCP_MUTATION_TOOL_NAMES


def mcp_tool_filter(_is_oauth_connection: bool) -> list[str] | None:
    """Exclude tools from tools/list when the token tier is too low.

    tools/call still enforces require_mcp_* for defense in depth.
    """
    ctx = mcp_auth_ctx_var.get()
    if ctx is None:
        return None
    tier = scope_tier(ctx.scopes_raw)
    if tier == APPLY_SCOPE:
        return None
    if tier == PROPOSE_SCOPE:
        return sorted(MCP_APPLY_TOOL_NAMES)
    return sorted(MCP_MUTATION_TOOL_NAMES)