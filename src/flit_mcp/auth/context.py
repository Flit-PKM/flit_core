from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE, parse_scopes, tier_includes


McpAuthMethod = Literal["mcp_oauth", "mcp_api_key"]


@dataclass(frozen=True)
class McpAuthContext:
    user_id: int
    scopes_raw: str
    auth_method: McpAuthMethod
    credential_id: str | None = None

    @property
    def scopes(self) -> set[str]:
        return parse_scopes(self.scopes_raw)

    def allows_propose(self) -> bool:
        return tier_includes(self.scopes_raw, PROPOSE_SCOPE)

    def allows_apply(self) -> bool:
        return tier_includes(self.scopes_raw, APPLY_SCOPE)

    def to_claims_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "scopes": self.scopes_raw,
            "auth_method": self.auth_method,
        }