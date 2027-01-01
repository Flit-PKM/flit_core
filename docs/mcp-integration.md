# Flit MCP Integration Guide

When `MCP_ENABLED=true`, Flit exposes a JSON-RPC 2.0 MCP server at `POST /mcp`. Authentication uses OAuth (recommended) or API keys (`flit_mcp_…`).

## Tools

| Tool | Scope |
|------|-------|
| `search`, `read`, `links` | read |
| `review` list | read |
| `suggest_edit` | propose |
| `review` accept/reject, `create_note` | apply |
| `suggest_edit` with `apply: true` | apply |

Initialize `instructions` lists the user's vaults, marks the default (oldest vault), then appends the guidance from `skills/flit/SKILL.md`. `create_note` accepts optional `vault` as an id or exact name, and optional `follows` as a note id. Search, read, and links include the vault name. There is no delete tool.

## Discovery

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/catalog` | Machine-readable tools + resources |
| `GET /mcp/docs` | This guide |
| `POST /mcp` | JSON-RPC |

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

See [README.md](../README.md) and [vault-core.md](vault-core.md).
