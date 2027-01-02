# AGENTS.md — src/flit_mcp

MCP JSON-RPC server, OAuth authorization-server HTML/HTTP, API keys.

## File map

- `tools/space.py` — search, read, links, suggest_edit, review, create_note
- `oauth/` — authorize/consent/token, CIMD, DCR, HTML
- `auth/` — resolve MCP Bearer/API key; `require_mcp_propose` / `require_mcp_apply`
- `rate_limit.py` — process-local sliding window
- Entitlement for MCP usage is enforced once in `router_setup._mcp_auth_validator`

## Invariants

- MCP tokens ≠ login JWTs (`MCP_TOKEN_TYPE` / resolve path).
- `suggest_edit` needs propose; `apply: true`, create, and review accept/reject need apply. No delete tool.
- Initialize instructions list only the agent's allowed spaces, then guidance loaded from `skills/flit/SKILL.md`. New agents get the owner's default space only. Default space is the oldest; create auto-makes `Notes` if none exist.
- Browser OAuth POSTs must bind to the authorize session cookie.
- `logo_uri` in HTML must be https or same-origin path only.

## See also

- [../../AGENTS.md](../../AGENTS.md)
- [../../docs/mcp-integration.md](../../docs/mcp-integration.md)
