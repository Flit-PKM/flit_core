# Flit v2 API contract

See [v2-breaking-changes.md](v2-breaking-changes.md) for migration.

IDs are ULID strings (26 chars). Note content is a single markdown `body` with YAML frontmatter (`title`, `status`, `notebook`, `tags`). Valid `status` values: `draft`, `review`, `done`, `archived`.

Errors use `{ "detail": "<message>" }` except request validation (`422`, FastAPI error list). Common statuses: `400` validation, `401` auth, `403` entitlement/forbidden, `404` not found, `409` version or stale conflict.

## Auth

| Surface | Token | How to get it |
|---------|--------|----------------|
| Notes, proposals, comments, events, undo | Login JWT | `POST /api/auth/login-json` → `{ "access_token", "token_type": "bearer" }` |
| Sync v2 | Connected-app OAuth access token | `POST /api/connect/exchange` |
| MCP | MCP OAuth token or `flit_mcp_…` API key | See [mcp-integration.md](mcp-integration.md) |

Send `Authorization: Bearer <token>`. Login JWTs and OAuth/MCP tokens are not interchangeable.

## Notes (`JWT`)

### `GET /api/v2/notes`

Query: `search`, `status`, `notebook`, `tags` (repeatable), `skip` (default 0), `limit` (default 50, max 200).

Filters apply together. Archived notes are omitted unless `status=archived`. Status is applied before paging, so a page is not shortened by a post-limit filter.

Response: list of

```json
{
  "id": "01J...",
  "title": "Hello",
  "snippet": "markdown excerpt",
  "version": 1,
  "status": "draft",
  "updated_at": "2026-12-23T12:00:00"
}
```

### `POST /api/v2/notes`

Body: `{ "body": "<markdown with frontmatter>" }` → `201` note object.

### `GET /api/v2/notes/{id}`

```json
{
  "id": "01J...",
  "user_id": 1,
  "title": "Hello",
  "body": "---\ntitle: Hello\nstatus: draft\ntags: []\n---\nHello v2\n",
  "version": 1,
  "updated_by": "user",
  "created_at": "...",
  "updated_at": "..."
}
```

### `PATCH /api/v2/notes/{id}`

Body: `{ "body": "...", "base_version": 1 }`. `base_version` is optional; mismatch → `409`.

### `POST /api/v2/notes/{id}/undo`

Restores the previous `note_versions` snapshot, sets `notes.version` to that snapshot, and deletes later version rows so the next save does not collide.

### `GET /api/v2/notes/{id}/proposals`

Query: `state`, `limit`. Response: `{ "proposals": [ { "id", "note_id", "reason", "state", "created_at" } ] }`.

### `GET /api/v2/notes/{id}/versions`

Response: `{ "versions": [ { "version", "actor", "created_at" } ] }` newest first.

### `GET /api/v2/notes/{id}/versions/{v}/diff?against={u}`

`against` defaults to `v - 1`. Response:

```json
{
  "note_id": "01J...",
  "version": 2,
  "against": 1,
  "unified_diff": "...",
  "body": "...",
  "against_body": "..."
}
```

## Proposals (`JWT`)

### `GET /api/v2/proposals?state=&note_id=&limit=`

`{ "proposals": [ { "id", "note_id", "reason", "state", "created_at" } ] }`

### `GET /api/v2/proposals/{id}`

Diff payload: `id`, `note_id`, `title`, `reason`, `state`, `author`, `user_note`, `base_version`, `current_version`, `is_stale`, `base_body`, `current_body`, `proposed_body`, `unified_diff`, `hunks[]` (`id`, `header`, `old_start`, `old_lines`, `new_start`, `new_lines`, `patch_fragment`), `created_at`, `resolved_at`.

### `POST /api/v2/proposals/{id}/accept`

Applies the proposed body. If `base_version` is set and does not match the live note version, returns `409` and does not change the note.

Success: `{ "proposal_id", "state": "accepted", "note_id", "version" }`

### `POST /api/v2/proposals/{id}/reject`

Body: `{ "user_note": "..." }` optional. `{ "proposal_id", "state": "rejected" }`

### `POST /api/v2/proposals/{id}/accept-edited`

Body: `{ "body": "..." }`. Same stale check as accept.

## Comments (`JWT`)

### `GET /api/v2/comments?note_id=&resolved=&limit=`

List of comment objects.

### `POST /api/v2/comments`

Body: `{ "note_id", "body", "anchor"?: {}, "reply_to"?: "<comment id>" }` → `201`

```json
{
  "id": "01J...",
  "note_id": "01J...",
  "body": "Please tighten this.",
  "author": "user",
  "resolved": false,
  "thread_id": null,
  "anchor": null,
  "created_at": "..."
}
```

### `PATCH /api/v2/comments/{id}`

Body: `{ "body"?: "...", "resolved"?: true }`

## Events (`JWT`)

### `GET /api/v2/events?since=<seq>&limit=`

```json
{
  "events": [
    {
      "seq": 12,
      "ts": "...",
      "actor": "user",
      "type": "note.updated",
      "note_id": "01J...",
      "proposal_id": null,
      "comment_id": null,
      "summary": { "version": 2, "title": "Hello", "status": "draft" }
    }
  ],
  "next_seq": 12
}
```

Event types include `note.created`, `note.updated`, `note.status_changed`, `proposal.created`, `proposal.resolved`, `comment.created`, `comment.updated`.

## Sync v2 (connected-app OAuth)

When billing is configured, these routes require an active entitlement.

### `POST /api/v2/sync/notes/push`

Request: `[ { "id"?: "01J...", "version"?: 1, "body": "..." } ]`

- Omit `id` to create.
- On update, `version` must match the server or the call returns `409`.

Response: `[ { "id", "version", "status": "created"|"updated" } ]`

### `GET /api/v2/sync/notes?skip=&limit=`

First-sync pull. Includes archived notes.

`{ "notes": [ { "id", "version", "title", "body", "updated_at", "updated_by" } ] }`

### `GET /api/v2/sync/events?since_seq=&limit=`

Same event shape as `GET /api/v2/events`, authenticated with the connected-app token.

Typical catch-up: pull notes once, then poll sync events and fetch changed notes by id from a later pull or from local apply of push acks.

## MCP tools

Auth: MCP OAuth or API key. Scopes: `notes:read`, `notes:propose`, `notes:apply`. Optional grants in the scope string: `apply:notebook=<name>`, `apply:tag=<name>`. If any `apply:` grant is present, `write(mode=apply)` is allowed only when the note notebook or a tag matches.

| Tool | Scope | Arguments | Result |
|------|--------|-----------|--------|
| `search` | `notes:read` | `query?`, `tags?`, `status?`, `notebook?`, `updated_after?`, `limit=10`, `cursor?` | `{ results: [{ id, title, snippet, tags, status, updated_at, score }], next_cursor }` |
| `read` | `notes:read` | `id`, `include?` (`backlinks`, `comments`, `proposals`) | `{ id, title, version, body, backlinks?, comments?, pending_proposals? }` |
| `write` | `notes:propose` or `notes:apply` | `reason`, `id?`, `base_version?`, `patch?` xor `content?`, `mode=propose\|apply` | applied `{ note_id, version, state }` or proposal `{ proposal_id, note_id, state }` |
| `comment` | `notes:propose` | `note_id`, `body`, `anchor?`, `reply_to?`, `resolve?` | `{ comment_id }` |
| `changes` | `notes:read` | `since?`, `types?`, `limit=50` | `{ events, next_seq }` |
| `review` | `notes:read` | `state=pending`, `note_id?`, `limit=50` | `{ proposals: [...] }` |

Resources: `flit://note/{id}` (`text/markdown`), `flit://inbox` (JSON).

On save, frontmatter `tags` are reconciled to relational categories by name. Search `tags` match frontmatter tags or linked category names; every listed tag must match.
