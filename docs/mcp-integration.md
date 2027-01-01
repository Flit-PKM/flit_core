# Flit MCP Integration Guide

When `MCP_ENABLED=true`, Flit exposes a JSON-RPC 2.0 MCP server at `POST /mcp`. Authentication uses OAuth (recommended) or API keys (`flit_mcp_…`).

Vault MCP tools are not registered yet. `tools/list` returns an empty list. The only resource is `flit://user/profile`.

## Discovery

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/catalog` | Machine-readable tools + resources |
| `GET /mcp/docs` | This guide |
| `POST /mcp` | JSON-RPC: `tools/list`, `tools/call`, `resources/list`, `resources/read` |

Required headers:

```
MCP-Protocol-Version: 2025-06-18
Authorization: Bearer <token>
```

## Authentication

OAuth and API keys work as before. Scopes remain `read`, `propose`, and `apply`. When billing is configured, MCP calls require an active subscription or access-code grant.

## Resources

| URI | Content |
|-----|---------|
| `flit://user/profile` | User profile JSON |

## Local development

```bash
MCP_ENABLED=true
PUBLIC_BASE_URL=http://127.0.0.1:8000
curl -s 'http://127.0.0.1:8000/mcp/catalog?detail=summary'
```

See [README.md](../README.md) for OAuth setup, CORS, and entitlement details.
