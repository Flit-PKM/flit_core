# Flit v2 API contract

See [v2-breaking-changes.md](v2-breaking-changes.md) for migration.

IDs are ULID strings (26 chars). Note content is a single markdown `body` with YAML frontmatter (`title`, `status`, `notebook`, `tags`). Valid `status` values: `draft`, `review`, `done`, `archived`.

Errors use `{ "detail": "<message>" }` except request validation (`422`, FastAPI error list). Common statuses: `400` validation, `401` auth, `403` entitlement/forbidden, `404` not found, `409` version or stale conflict.

## Auth

| Surface | Token | How to get it |
|---------|--------|----------------|
| Notes, proposals, comments, events, undo, categories, relationships, note-category links, vault export/import | Login JWT | `POST /api/auth/login-json` → `{ "access_token", "token_type": "bearer" }` |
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

## Categories (`JWT`)

IDs are ULIDs. Deletes are soft-deletes. Names are unique per user.

### `GET /api/v2/categories?skip=&limit=`

List of `{ id, user_id, name, version, created_at, updated_at, is_deleted }`.

### `POST /api/v2/categories`

Body: `{ "name": "Work" }` → `201`. Duplicate name → `409`.

### `GET /api/v2/categories/{id}`

### `PUT` / `PATCH /api/v2/categories/{id}`

Body: `{ "name": "Projects" }`. Renaming rewrites that tag on notes that currently have the category attached.

### `DELETE /api/v2/categories/{id}` → `204`

Detaches the category from notes and removes the matching frontmatter tag.

### `GET /api/v2/categories/{id}/notes?skip=&limit=`

`{ "notes": [ { "id", "title", "version" } ] }`

## Note categories (`JWT`)

### `POST /api/v2/note-categories`

Body: `{ "note_id", "category_id" }` → `201` `{ note_id, category_id, version, created_at, updated_at, is_deleted }`.

Attach also adds the category name to the note frontmatter `tags`.

### `DELETE /api/v2/note-categories/{note_id}/{category_id}` → `204`

Detach also removes that name from frontmatter `tags`.

### `GET /api/v2/notes/{id}/categories`

List of category objects attached to the note.

On note save, frontmatter `tags` still create or revive matching categories and links. Graph attach/detach keeps tags and links aligned.

## Relationships (`JWT`)

Composite key is `(note_a_id, note_b_id)`. Types: `FOLLOWS_ON`, `SIMILAR_TO`, `CONTRADICTS`, `REFERENCES`, `RELATED_TO`.

### `GET /api/v2/relationships?note_id=`

`note_id` is required. Returns relationships for that note whose peer note is owned by the user.

### `POST /api/v2/relationships`

Body: `{ "note_a_id", "note_b_id", "type" }` → `201`. Same pair again → `409`. A previously deleted pair is revived.

### `GET /api/v2/relationships/{note_a_id}/{note_b_id}`

### `PATCH /api/v2/relationships/{note_a_id}/{note_b_id}`

Body: `{ "type": "REFERENCES" }`

### `DELETE /api/v2/relationships/{note_a_id}/{note_b_id}` → `204`

### `GET /api/v2/notes/{id}/relationships`

Same list as `GET /api/v2/relationships?note_id=`.

## Vault markdown (`JWT`)

Profile backup uses these routes. Export skips archived notes. Import always inserts new notes and never updates by title. Relationship wikilinks resolve only against notes created in the same import batch.

### `GET /api/v2/vault/markdown-export`

`application/zip`. One UTF-8 `.md` file per non-archived note at the archive root. Filename is `{sanitized_title}_{ulid}.md`. Each file has YAML frontmatter (`title`, `status`, `notebook`, `tags`, `categories`, `created`, `updated`) and the markdown body. Typed links are appended as `## Relationships` with labels `Follows to` / `Follows from` / `Similar To` / `Contradicts` / `References` / `Related To`. Empty vault → `400`.

### `POST /api/v2/vault/markdown-import`

`multipart/form-data` field `file`: ZIP of root `.md` files, or a single `.md` file. Nested zip paths → `400`. v1 exports (`categories`, `DRAFT`/`PROCESSING`/`PUBLISHED`) are accepted; v1 statuses map to `draft` / `review` / `done`. Categories and tags become frontmatter `tags` and relational links. `## Relationships` is stripped from the stored body.

```json
{ "notes_imported": 2, "relationships_imported": 1, "relationships_skipped": 0 }
```

## Sync v2 (connected-app OAuth)

When billing is configured, these routes require an active entitlement.

Pull lists include soft-deleted graph rows so clients can apply deletes. Push is a batch, same shape as notes: omit id to create a category; send `version` on update or `409` on mismatch; `is_deleted: true` soft-deletes.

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

Typical catch-up: pull notes and graph once, then poll sync events and fetch changed notes by id from a later pull or from local apply of push acks.

### `GET /api/v2/sync/categories?skip=&limit=`

Includes deleted categories.

`{ "categories": [ { "id", "name", "version", "is_deleted", "updated_at" } ] }`

### `POST /api/v2/sync/categories/push`

Request: `[ { "id"?: "01J...", "version"?: 1, "name"?: "Work", "is_deleted"?: false } ]`

- Omit `id` to create (`name` required).
- On update, `version` must match or `409`.
- `is_deleted: true` soft-deletes and detaches notes.

Response: `[ { "id", "version", "status": "created"|"updated"|"deleted" } ]`

### `GET /api/v2/sync/relationships?skip=&limit=`

Includes deleted rows for notes owned by the user.

`{ "relationships": [ { "note_a_id", "note_b_id", "type", "version", "is_deleted", "updated_at" } ] }`

### `POST /api/v2/sync/relationships/push`

Request: `[ { "note_a_id", "note_b_id", "version"?, "type"?, "is_deleted"? } ]`

- Missing pair is created (`type` required). A deleted pair is revived.
- Version mismatch → `409`.

Response: `[ { "note_a_id", "note_b_id", "version", "status" } ]`

### `GET /api/v2/sync/note-categories?skip=&limit=`

Includes deleted links for notes owned by the user.

`{ "note_categories": [ { "note_id", "category_id", "version", "is_deleted", "updated_at" } ] }`

### `POST /api/v2/sync/note-categories/push`

Request: `[ { "note_id", "category_id", "version"?, "is_deleted"? } ]`

Attach and detach keep frontmatter `tags` aligned. Version mismatch → `409`.

Response: `[ { "note_id", "category_id", "version", "status" } ]`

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
