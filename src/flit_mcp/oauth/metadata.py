from __future__ import annotations

from flit_mcp.oauth.dcr import dcr_enabled
from service.mcp_oauth import mcp_issuer


def oauth_protected_resource_metadata() -> dict:
    issuer = mcp_issuer()
    return {
        "resource": f"{issuer}/mcp",
        "authorization_servers": [issuer],
        "scopes_supported": ["notes:read", "notes:propose", "notes:apply"],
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
        "scopes_supported": ["notes:read", "notes:propose", "notes:apply"],
        "client_id_metadata_document_supported": True,
    }
    if dcr_enabled():
        metadata["registration_endpoint"] = f"{issuer}/mcp/oauth/register"
    return metadata
