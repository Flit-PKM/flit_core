# Flit MCP Integration Guide

This guide describes how AI agents connect to Flit Core's MCP server.

## Overview

When `MCP_ENABLED=true`, Flit exposes a JSON-RPC 2.0 MCP server at `POST /mcp`. Notes are markdown documents with YAML frontmatter. Agents search, read, propose or apply edits, comment, watch the event feed, and review proposal outcomes.

## Discovery

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/catalog` | Machine-readable tools + `flit://` resources |
| `GET /mcp/catalog?detail=summary` | Lightweight catalog |
| `GET /mcp/docs` | This guide as markdown |
| `GET /openapi.json` | OpenAPI; includes `x-mcp-tools` when `MCP_OPENAPI_INCLUDE=true` |
| `POST /mcp` | JSON-RPC: `tools/list`, `tools/call`, `resources/list`, `resources/read` |

Required headers:

```
MCP-Protocol-Version: 2025-06-18
Authorization: Bearer <token>
```

## Authentication

### OAuth (recommended)

1. Client receives `401` on unauthenticated `POST /mcp` with `WWW-Authenticate` pointing to `/.well-known/oauth-protected-resource`.
2. User authorizes via `GET /mcp/oauth/authorize` (PKCE, `resource={PUBLIC_BASE_URL}/mcp`).
3. Client exchanges the code at `POST /mcp/oauth/token`.
4. Scopes: `notes:read`, `notes:propose`, `notes:apply`. Consent offers read-only vs full access. Legacy `read` / `read write` tokens still map onto those scopes.

Optional apply grants may be stored on the token: `apply:notebook=<name>` or `apply:tag=<name>`. If any grant is present, `write` with `mode=apply` succeeds only when the note matches.

### API keys

Create keys with a main-app JWT at `POST /mcp/api-keys`. Pass `Authorization: Bearer flit_mcp_…`.

### Managing access

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/connections` | List MCP OAuth sessions |
| `DELETE /mcp/connections/{id}` | Revoke a session |
| `GET /mcp/api-keys` | List API keys |
| `DELETE /mcp/api-keys/{id}` | Revoke a key |

These four require a main-app JWT. Connected-app sync tokens are separate.

## Tools

| Tool | Purpose |
|------|---------|
| `search` | List or search notes; snippets only. Filters: `query`, `tags`, `status`, `notebook`, `updated_after`, `limit`, `cursor` |
| `read` | Full markdown body. Optional `include`: `backlinks`, `comments`, `proposals` |
| `write` | Propose or apply an edit. Provide `reason` and exactly one of `patch` or `content`. Omit `id` to create |
| `comment` | Create, reply (`reply_to`), or resolve (`resolve` = comment id) |
| `changes` | Event cursor (`since`, `types`, `limit`) |
| `review` | List proposals by `state` / `note_id` |

Read-only tokens hide propose/apply tools from `tools/list` and block those calls.

`write` `mode=propose` stores a proposal for the user to accept or reject at `/api/v2/proposals`. `mode=apply` writes immediately when the token has `notes:apply` and any apply grants match. A stale `base_version` stores a `stale` proposal; this server does not 3-way rebase.

## Resources

| URI | Content |
|-----|---------|
| `flit://note/{note_id}` | Note markdown (`text/markdown`) |
| `flit://inbox` | Notes in `review` plus unresolved comments (`application/json`) |

## Example workflows

```
1. search(query="project alpha", status="draft", limit=10)
2. read(id=<note id>, include=["backlinks", "proposals"])
3. write(id=<note id>, base_version=3, patch=<unified diff>, reason="tighten intro", mode="propose")
4. review(state="pending")
5. changes(since=0)
```

## Errors and limits

Not-found errors mean the ULID is missing or not owned by the token user.

When billing is configured, MCP calls require an active subscription or access-code grant.

Per-user rate limits apply when `MCP_RATE_LIMIT_ENABLED=true` (default `120/minute`).

## Local development

```bash
MCP_ENABLED=true
PUBLIC_BASE_URL=http://127.0.0.1:8000

curl -s 'http://127.0.0.1:8000/mcp/catalog?detail=summary' | jq '.tools[].name'
```

See [README.md](../README.md) for OAuth setup, CORS, and entitlement, and [v2-api-contract.md](v2-api-contract.md) for REST and tool signatures.
