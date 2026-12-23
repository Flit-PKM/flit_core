from __future__ import annotations

from exceptions import AuthorizationError
from flit_mcp.auth.context import McpAuthContext


def require_mcp_propose(ctx: McpAuthContext) -> None:
    if not ctx.allows_propose():
        raise AuthorizationError(
            "This action requires notes:propose scope. Re-authorize with propose access."
        )


def require_mcp_apply(ctx: McpAuthContext) -> None:
    if not ctx.allows_apply():
        raise AuthorizationError(
            "This action requires notes:apply scope. Re-authorize with apply access."
        )


def require_mcp_read(ctx: McpAuthContext) -> None:
    if not ctx.allows_read():
        raise AuthorizationError("This action requires notes:read scope.")