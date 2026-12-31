from __future__ import annotations

from flit_mcp.oauth.dcr import dcr_enabled
from flit_mcp.scopes import APPLY_SCOPE, PROPOSE_SCOPE, READ_SCOPE
from service.mcp_oauth import mcp_issuer

_MCP_SCOPES = [READ_SCOPE, PROPOSE_SCOPE, APPLY_SCOPE]


def oauth_protected_resource_metadata() -> dict:
    issuer = mcp_issuer()
    return {
        "resource": f"{issuer}/mcp",
        "authorization_servers": [issuer],
        "scopes_supported": _MCP_SCOPES,
        "bearer_methods_supported": ["header"],
    }


def oauth_authorization_server_metadata() -> dict:
    issuer = mcp_issuer()
    metadata: dict = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/mcp/oauth/authorize",
        "token_endpoint": f"{issuer}/mcp/oauth/token",
        "revocation_endpoint": f"{issuer}/mcp/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
        "scopes_supported": _MCP_SCOPES,
        "client_id_metadata_document_supported": True,
    }
    if dcr_enabled():
        metadata["registration_endpoint"] = f"{issuer}/mcp/oauth/register"
    return metadata