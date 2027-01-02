# Flit MCP Integration Guide

When `MCP_ENABLED=true`, Flit exposes a JSON-RPC 2.0 MCP server at `POST /mcp`. Authentication uses OAuth (recommended) or API keys (`flit_mcp_…`).

## Tools

| Tool | Scope |
|------|-------|
| `search`, `read`, `links` | read |
| `review` list | read |
| `suggest_edit` | propose |
| `review` accept/reject, `create_note`, `update_note_meta` | apply |
| `suggest_edit` with `apply: true` | apply |

Initialize `instructions` lists only the spaces that agent may use, marks the space `create_note` uses when `space` is omitted, lists up to 100 tags from those spaces ordered by use (or says there are no tags yet), then appends the guidance from `skills/flit/SKILL.md`. A new API key or OAuth connection can use only the owner's default space. The owner changes that with `PUT /mcp/api-keys/{id}/spaces` or `PUT /mcp/connections/{id}/spaces` and `{space_ids}`. `create_note` accepts optional `space` as an id or exact name, optional `follows` as a note id, optional `tags`, and optional `relationships`. `content` is the Markdown body. `read` returns that body plus `tags` and `relationships`. `suggest_edit` line numbers match the body `read` returns. Search, read, and links include the space name. There is no delete tool.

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

OAuth and API keys work as before. Scopes remain `read`, `propose`, and `apply`. When billing is configured, creating an API key, completing MCP OAuth, and every MCP call require an active subscription or access-code grant. Unpaid requests return HTTP 402 with `Agent connections need Flit Core`.

## Resources

| URI | Content |
|-----|---------|
| `flit://user/profile` | User profile JSON |

See [README.md](../README.md) and [space-core.md](space-core.md).
