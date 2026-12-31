from __future__ import annotations

from exceptions import AuthorizationError
from flit_mcp.auth.context import McpAuthContext
from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE


def require_mcp_propose(ctx: McpAuthContext) -> None:
    if not ctx.allows_propose():
        raise AuthorizationError(
            "This action requires propose scope or higher. "
            "Re-authorize with propose or apply scope."
        )


def require_mcp_apply(ctx: McpAuthContext) -> None:
    if not ctx.allows_apply():
        raise AuthorizationError(
            "This action requires apply scope. Re-authorize with apply scope."
        )