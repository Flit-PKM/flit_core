"""MCP tool visibility by OAuth/API key scope."""

from __future__ import annotations

from flit_mcp.auth.contextvar import get_current_mcp_auth

MCP_MUTATION_TOOLS = frozenset({"write", "comment"})
MCP_APPLY_ONLY = frozenset({"write"})


def mcp_tool_filter(_is_oauth_connection: bool) -> list[str] | None:
    ctx = get_current_mcp_auth()
    if ctx is None:
        return None
    hidden: list[str] = []
    if not ctx.allows_propose():
        hidden.extend(MCP_MUTATION_TOOLS)
    elif not ctx.allows_apply():
        # write still listed but apply mode downgrades at runtime
        pass
    if not ctx.allows_read():
        return sorted(
            {
                "search",
                "read",
                "changes",
                "review",
                "write",
                "comment",
            }
        )
    return sorted(hidden) if hidden else None