# AGENTS.md — src/flit_mcp

MCP JSON-RPC server, OAuth authorization-server HTML/HTTP, API keys.

## File map

- `oauth/` — authorize/consent/token, CIMD, DCR, HTML
- `auth/` — resolve MCP Bearer/API key
- `rate_limit.py` — process-local sliding window
- Entitlement for MCP usage is enforced once in `router_setup._mcp_auth_validator`

## Invariants

- MCP tokens ≠ login JWTs (`MCP_TOKEN_TYPE` / resolve path).
- Vault MCP tools are not registered yet. `tools/list` is empty.
- Browser OAuth POSTs must bind to the authorize session cookie.
- `logo_uri` in HTML must be https or same-origin path only.

## See also

- [../../AGENTS.md](../../AGENTS.md)
- [../../docs/mcp-integration.md](../../docs/mcp-integration.md)
