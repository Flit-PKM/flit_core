# Space storage

Flit stores Markdown spaces. The old notes, categories, relationships, and sync APIs are gone. Import an old export ZIP with `POST /api/v1/spaces/{space_id}/import` or `scripts/import_space_export.py`. Export a space with `GET /api/v1/spaces/{space_id}/export`.

## Decisions

- Flit owns `.md` only. A note is its exact raw UTF-8 bytes (CRLF and BOM preserved), a space-relative POSIX path, and `content_sha256`.
- Each note has a permanent client-generatable ULID `file_id`. File IDs are unique across the account, so file routes do not include the space. Renames change `path` only. Paths are unique per space case-insensitively.
- An account may own several spaces. A space has a single owner. Space and file routes are login-JWT and owner-scoped.
- The default space is the owner's oldest space. Creating a note without `space_id` uses that space. If the owner has no space, Flit creates one named `Notes`.
- `pinned` is a DB flag on `space_files`, default false. It is never written to Markdown or frontmatter.
- `color` is a DB-only nullable hue `0-359` on `space_files`. Null means no color. It is never written to Markdown or frontmatter. The old notes table stored color as a free-form string; this API uses an integer hue.
- Delete is permanent. The `space_files` row is removed. A `sync_events` tombstone remains.
- Links, tags, typed relationships, and chunk embeddings are derived indexes rebuilt on write.
- Link resolution: exact space path, then unique filename stem, then alias.
- Typed relationships live in frontmatter: `follows`, `contradicts`, `supports`, `similar_to`, `references`, `related`. `follows: ["[[X]]"]` means this note comes after X.
- Tags: frontmatter `tags` and inline `#tags`. `#project` matches `#project/flit`.
- Frontmatter patches never re-dump YAML.
- Agent edits are `file_suggestions` until accepted. Accept writes through the normal file path. Accepting an insert or delete re-anchors the other pending suggestions on that file and updates their `base_sha256`. A pending suggestion on a deleted line is dropped. A write that changes frontmatter line count while the body line count stays the same shifts pending body suggestions. A direct body PUT does not remap lines; the expected-text check decides staleness. If the expected line no longer matches, the suggestion is dropped and the result is `stale`. Listing also drops stale rows.

### Follows labels in the old export

```python
# `follows: ["[[X]]"]` on a note means this note comes after X.
# "Follows from [[X]]" on note A means A follows X.
# "Follows to [[Y]]" on note A means Y follows A.
EXPORT_FOLLOWS_FROM_MEANS_NOTE_FOLLOWS_TARGET = True
EXPORT_FOLLOWS_TO_MEANS_TARGET_FOLLOWS_NOTE = True
```

## HTTP API

All routes require a login JWT. A user only sees their own spaces.

| Method | Path | Purpose |
|--------|------|---------|
| GET/POST | `/api/v1/spaces` | List / create |
| PATCH/DELETE | `/api/v1/spaces/{space_id}` | Rename / delete space |
| POST | `/api/v1/spaces/{space_id}/import` | Import an old export ZIP |
| GET | `/api/v1/spaces/{space_id}/export` | ZIP of the space's `.md` files at their paths; raw stored bytes; filename `<space name>.zip` |
| GET | `/api/v1/files` | List the owner's notes; optional `space_id`, `tag`, `pinned=true`. Ordered pinned first, then most recently updated. Items include `updated_at` and `tags` |
| POST | `/api/v1/files?path=` | Create from raw Markdown; optional `space_id`, `file_id`, and `follows` |
| GET/PUT/PATCH/DELETE | `/api/v1/files/{file_id}` | Read, write raw Markdown, PATCH `{path}`, `{pinned}`, and/or `{color}`, delete |
| GET | `/api/v1/files/{file_id}/links` | Outgoing links, backlinks, relationships and inverses |
| GET | `/api/v1/files/{file_id}/suggestions` | Pending suggestions; stale rows are dropped |
| GET | `/api/v1/search?q=` | Hybrid search across spaces (max-normalized `ts_rank` + embedding cosine). Optional `space_id` and `tag`. Hits include `tags` and `preview` |
| POST | `/api/v1/suggestions/{id}/accept` | Apply a suggestion |
| POST | `/api/v1/suggestions/{id}/reject` | Drop a suggestion |
| GET | `/api/v1/tags` | Tag counts; optional `space_id` |
| PATCH | `/api/v1/tags/{tag}` | Rename a tag in frontmatter and inline `#tag` (nested `#tag/child` becomes `#new/child`); `{name}`; optional `space_id`. `{tag}` is a path converter so `/` is allowed |
| DELETE | `/api/v1/tags/{tag}` | Remove a tag from frontmatter and turn inline `#tag` into plain `tag`; optional `space_id` |

Write accepts optional `base_sha256`. A mismatch returns 409.

## MCP tools

| Tool | Scope | Purpose |
|------|-------|---------|
| `search` | read | Keyword search |
| `read` | read | Read body, tags, and relationships by `file_id` or `path` |
| `links` | read | Links and relationships |
| `review` | read to list; apply to accept/reject | Suggestion review; listed lines match the note body |
| `suggest_edit` | propose; `apply: true` needs apply | Propose or immediately apply a body line edit |
| `create_note` | apply | Create a note from a Markdown body; optional `follows`, `tags`, and `relationships` |
| `update_note_meta` | apply | Add or remove tags and relationships on an existing note |

MCP initialize `instructions` lists the agent's allowed spaces, marks the space used when `create_note` omits `space`, lists up to 100 tags from those spaces ordered by use, then appends the guidance from `skills/flit/SKILL.md`. A new agent is granted only the owner's default space. `create_note` takes optional `space` as an id or exact name. If `space` is omitted, it uses the default space when that space is allowed, otherwise the agent's first allowed space, or errors if none are allowed. With `follows`, the new note uses the followed note's space unless `space` is given. Search, read, links, suggestions, create, and meta updates cannot touch a space outside the agent's grants. Search, read, and links include `space_id` and space name. There is no delete tool. MCP `read` returns the Markdown body without frontmatter.

Owner routes: `GET /mcp/api-keys` and `GET /mcp/connections` include `space_ids`. `PUT /mcp/api-keys/{id}/spaces` and `PUT /mcp/connections/{id}/spaces` take `{space_ids}` and replace the grant set. Deleting a space removes its grants.

`POST /api/v1/files?path=` with `follows={file_id}` creates the note in the followed note's space unless `space_id` is given, and writes the same `follows` frontmatter.

Suggestion list items are `{id, file_id, op, line, expected, new_text, base_sha256, created_by, created_by_name}`. `created_by_name` is the API key name or OAuth client name.

Not in this layer: sync endpoints, attachments.

Search loads `embedding-model/flit-embed-v3` (or `FLIT_EMBED_MODEL_DIR`). Each note is chunked by the bundle; only the 384-d vectors are stored, keyed by `file_id` and `space_id`. Keyword `ts_rank` is divided by the best hit in that query, then added to cosine. Semantic neighbours below cosine 0.2 are dropped; keyword hits stay. Results are capped at 20. If the model or `torch` is missing, search falls back to lexical ranking.

## Schema

| Table | Role |
|-------|------|
| `spaces` | ULID id, owner `user_id`, name, per-space `last_seq` |
| `mcp_space_grants` | Agent (`auth_method` + credential id) to allowed `space_id` |
| `space_files` | Current `.md` head, including DB-only `pinned` and `color` |
| `file_revisions` | Append-only snapshots |
| `file_suggestions` | Pending line edits |
| `note_links` | Parsed links |
| `note_relationships` | Derived typed edges |
| `note_tags` | Display tag plus `tag_lower` |
| `note_embeddings` | Per-chunk vectors for a file; rebuilt on write |
| `sync_events` | Per-space change feed for a later sync API |
