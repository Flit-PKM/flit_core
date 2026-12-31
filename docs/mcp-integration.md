# Flit MCP Integration Guide

This guide describes how AI agents and external clients connect to Flit Core's MCP server for personal knowledge management (PKM).

## Overview

When `MCP_ENABLED=true`, Flit exposes a JSON-RPC 2.0 MCP server at `POST /mcp` with six note tools: `search`, `read`, `write`, `edit`, `review`, and `delete`. Authentication uses OAuth (recommended) or API keys (`flit_mcp_…`).

Accepted note markdown is the source of truth. `edit` proposes single-line splices; `review` lists, accepts, or rejects those proposals. Categories and relationships are reached through `search`, `read`, and `write`.

**Clean break:** previous tools (`list_notes`, `get_note`, `create_note`, `update_note`, `append_to_note`, `search_tools`, category/relationship CRUD, `query_graph`) are removed. Update MCP clients to the six-tool surface.

## Discovery

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/catalog` | Machine-readable tools + `flit://` resources (server metadata, groups, tags, examples) |
| `GET /mcp/catalog?detail=summary` | Lightweight catalog: names, descriptions, tags — omits `input_schema` |
| `GET /mcp/catalog?group=notes` | Filter catalog tools by category |
| `GET /mcp/catalog?tag=graph` | Filter catalog tools by tag |
| `GET /mcp/docs` | This integration guide as markdown |
| `GET /openapi.json` | Full OpenAPI spec; includes `x-mcp-tools` when `MCP_OPENAPI_INCLUDE=true` |
| `POST /mcp` | JSON-RPC: `tools/list`, `tools/call`, `resources/list`, `resources/read` |

Required header for MCP requests:

```
MCP-Protocol-Version: 2025-06-18
Authorization: Bearer <token>
```

### Tool naming in client UIs

Flit registers short verb names (`search`, `read`, `write`). Some MCP hosts (including multi-server aggregators) may **prefix** callable names in their UI (e.g. `flit_note___search`). Always match on the Flit tool name suffix / catalog `name` field, not the host-specific prefix.

### Catalog shape

`GET /mcp/catalog` returns:

- `server` — name, version, description, `base_url`, auth summary, capabilities (`max_batch_size`, `return_modes`, rate-limit hint)
- `groups` — category → tool name lists (`notes`)
- `tools` — each with `name`, `description`, `category`, `tags`, `scopes`, `short_description`, `examples`, and (when `detail=full`) `input_schema`
- `resources` — URI templates with `mime_type: application/json`

## Authentication

### OAuth (recommended for desktop agents)

1. Client receives `401` on unauthenticated `POST /mcp` with `WWW-Authenticate` pointing to `/.well-known/oauth-protected-resource`.
2. User authorizes via `GET /mcp/oauth/authorize` (PKCE, `resource={PUBLIC_BASE_URL}/mcp`). Native clients may use loopback redirects with an ephemeral port when their CIMD registers `http://127.0.0.1/…` or `http://localhost/…` (RFC 8252).
3. Client exchanges code at `POST /mcp/oauth/token`.
4. Scopes (tiers): `read`, `propose`, or `apply` (each includes everything below it). OAuth clients may send several space-separated scope names (for example `read propose apply`); Flit stores the **highest** tier requested.

### API keys

Create keys with a main-app JWT at `POST /mcp/api-keys`. Pass the key as `Authorization: Bearer flit_mcp_…`.

### Managing access (frontend / settings UI)

| Endpoint | Purpose |
|----------|---------|
| `GET /mcp/connections` | List active MCP OAuth sessions (client name, scopes, expiry) |
| `DELETE /mcp/connections/{id}` | Revoke an OAuth session (refresh + access tokens) |
| `GET /mcp/api-keys` | List user-managed API keys (prefix only) |
| `DELETE /mcp/api-keys/{id}` | Revoke an API key |

All four require a main-app JWT (`Authorization: Bearer <jwt>`). Sync device pairing (`/api/connected-apps`) is separate and does not include MCP agents.

## Connected apps (sync)

Pairing uses `POST /api/connect/exchange` with the same three tiers (`read`, `propose`, `apply`). No legacy `read write`.

| Tier | Sync API | `/api/notes/{id}/edits` (REST) |
|------|----------|------------------------------|
| `read` | Compare + GET pull | `GET` list pending; review `action=list` |
| `apply` | + POST push | + review accept / reject |

Connected-app pairing accepts **`read`** or **`apply`** only (`propose` is MCP agents). Creating line-edit proposals is **`edit` on MCP**; humans and apps accept/reject via REST or direct `PUT` / sync push.

Revoke devices and re-pair after upgrading; tokens with unknown stored scopes are rejected.

### xAI / Grok and similar hosts

1. Register or obtain an MCP API key (`read`, `propose`, or `apply`) or complete OAuth against Flit's authorization server.
2. Point the host at `https://<your-host>/mcp` with `MCP-Protocol-Version: 2025-06-18`.
3. Prefer `GET /mcp/catalog?detail=summary` first to reduce context, then call specific tools with full schemas.
4. Use the lowest tier that fits: `read` for research, `propose` for agents that only suggest edits, `apply` when the agent may create/delete notes or accept/reject proposals.

## Scopes (read / propose / apply)

Tiers are cumulative:

| Tier | `tools/list` includes | Blocked on `tools/call` |
|------|----------------------|-------------------------|
| `read` | `search`, `read`, `review` | `edit`, `write`, `delete`; `review` accept/reject |
| `propose` | above + `edit` | `write`, `delete`; `review` accept/reject |
| `apply` | all six tools | — |

`review` with `action=list` works on any tier. `review` accept/reject requires `apply`.

**Clean break:** MCP credentials must store `read`, `propose`, or `apply` only. Revoke API keys and OAuth connections that still use `read write` or any other value; re-authorize with a tier above.

## Note markdown and line edits

- `read` returns **accepted** markdown. Pending proposals are listed separately and are not applied until `review` accept.
- Body lines are `markdown.split("\\n")` with 0-based indexes. Do not prefix line numbers into the markdown.
- Each slot holds at most one pending op: `title`, a body `line`, or an `insert_after` anchor (`-1` inserts before the first line).
- Propose-time `expected` text must match the accepted title, target line, or neighbor line. Mismatch is a stale edit — `read` and retry.
- Direct human or sync title/body edits drop **stale** proposals only; unrelated pending edits stay until accept/reject.
- Accepting one splice **re-anchors** other pending edits when line indexes shift (insert/delete); only proposals that no longer match accepted text are dropped.

### REST UI (pending edits)

| Use | Endpoint |
|-----|----------|
| List proposals | `GET /api/notes/{id}/edits` → `NoteLineEditRead[]` (or `line_edits` on `GET /api/notes/{id}`) |
| Accept / reject | `POST /api/notes/{id}/edits/review` with `action` accept or reject → `NoteLineEditReviewResultResponse` (`content`, `version`, `pending_count`, `line_edits`) |
| Do not use for listing | `POST …/review` with `action=list` (same data as GET, MCP parity only) |
- `replace` / `delete` / `insert_after` operate on a single line (`new_text` cannot contain a newline).
- Proposing, accepting, or rejecting bumps `note.version` so sync clients can pull the new revision, including `line_edits`. `state_hash` and full-text search stay on accepted content until accept.

## Token-efficient content controls

Large notes can consume context quickly. Use these parameters on `search` and `read`:

| Parameter | Values | Effect |
|-----------|--------|--------|
| `return_mode` | `full`, `metadata`, `snippet` | `metadata` omits body and adds `snippet`; `snippet` returns a short excerpt. `search` defaults to `snippet`; `read` defaults to `full`. |
| `max_content_chars` | integer | Truncates content with `…` in `full` or `snippet` mode |
| `return_format` (`search` with `linked_to`) | `flat` (default), `tree` | `flat` returns deduplicated `nodes` + `edges`; `tree` returns nested `root` with `children` |

**Recommendations:**

- **`search`**: use `return_mode=metadata` or `snippet` for discovery.
- **`read`**: use `return_mode=full` when you need the complete accepted body and line indexes for `edit`.
- **`search(linked_to=...)`**: defaults to snippet/flat. Use `return_format=tree` when branching paths matter.

All shaped responses include `content_length` when content metadata is available.

## Example agent workflows

### Discover, read, propose, review

```
1. GET /mcp/catalog?detail=summary
2. search(query="project alpha", return_mode="snippet", limit=20)
3. read(note_id=<id>)
4. edit(note_id=<id>, op="replace", line=3, expected="<current line>", new_text="<new line>")
5. review(note_id=<id>, action="list")
6. review(note_id=<id>, action="accept")   # or reject; or edit the same slot again
```

### Research a topic in your notes

```
1. search(query="project alpha", category="work", return_mode="metadata", limit=20)
2. read(note_id=<promising id>)
3. search(linked_to=<id>, max_depth=2, relation_type="REFERENCES")
```

### Capture a note and append a line

```
1. write(title="Meeting log", content="## 2026-05-31\nInitial context", categories=["work"])
2. read(note_id=<id>)
3. edit(note_id=<id>, op="insert_after", after_line=1, expected="Initial context", new_text="Decision: ship line-edit review.")
4. review(note_id=<id>, action="accept")
```

## Tool reference

| Tool | Scope | Purpose |
|------|-------|---------|
| `search` | read | Find notes by text, category, pin/date filters, or relationship graph (`linked_to`) |
| `read` | read | Accepted markdown, `line_count`, pending edits, categories, relationships |
| `write` | apply | Create a note; optional category names and `related_to` links |
| `edit` | propose | Propose a title replace or a single-line body splice |
| `review` | read (list); apply (accept/reject) | List pending edits, or accept/reject one slot or all |
| `delete` | apply | Soft-delete a note and drop pending edits |

Meaning-based `search` is planned; current `query` uses prefix, substring, and fuzzy matching.

## Error handling

Not-found errors include actionable hints, for example:

```
Note 42 not found or access denied. Verify the ID via search.
```

Stale edits fail closed:

```
Stale edit: expected text does not match the accepted note. Call read and retry.
```

When billing is configured, MCP calls require an active subscription or access-code grant.

## Rate limiting

Per-user rate limits apply when `MCP_RATE_LIMIT_ENABLED=true` (default `120/minute`). The catalog `server.capabilities.rate_limit` field advertises the configured limit string. Reduce call volume with `search` `return_mode=snippet|metadata` and by reading only the notes you need.

## Resources

| URI | Content |
|-----|---------|
| `flit://user/profile` | User profile JSON (`application/json`) |
| `flit://note/{note_id}` | Single note (`NoteRead`, no embedded graph) |
| `flit://category/{category_id}` | Category JSON |

## Local development

```bash
# Enable MCP in .env
MCP_ENABLED=true
PUBLIC_BASE_URL=http://127.0.0.1:8000

# List tools via catalog (summary)
curl -s 'http://127.0.0.1:8000/mcp/catalog?detail=summary' | jq '.tools[].name'

# Integration guide
curl -s http://127.0.0.1:8000/mcp/docs | head

# Call search (replace TOKEN)
curl -s -X POST http://127.0.0.1:8000/mcp \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -H "MCP-Protocol-Version: 2025-06-18" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":{"return_mode":"metadata","limit":5}}}'
```

See [README.md](../README.md) for OAuth setup, CORS, and entitlement details.
