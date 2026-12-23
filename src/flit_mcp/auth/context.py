from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from flit_mcp.scopes import (
    apply_restrictions,
    parse_scopes,
    scopes_allow_apply,
    scopes_allow_propose,
    scopes_allow_read,
)


McpAuthMethod = Literal["mcp_oauth", "mcp_api_key"]


@dataclass(frozen=True)
class McpAuthContext:
    user_id: int
    scopes_raw: str
    auth_method: McpAuthMethod
    client_id: str | None = None

    @property
    def scopes(self) -> set[str]:
        return parse_scopes(self.scopes_raw)

    def allows_read(self) -> bool:
        return scopes_allow_read(self.scopes)

    def allows_propose(self) -> bool:
        return scopes_allow_propose(self.scopes)

    def allows_apply(self) -> bool:
        return scopes_allow_apply(self.scopes)

    def apply_grants(self) -> list[str]:
        return apply_restrictions(self.scopes_raw)

    def to_claims_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "scopes": self.scopes_raw,
            "auth_method": self.auth_method,
            "client_id": self.client_id,
        }