# Vault storage

Flit stores Markdown vaults. The old notes, categories, relationships, sync, and markdown export/import APIs are gone. Import an old export ZIP with `POST /api/v1/vaults/{vault_id}/import` or `scripts/import_vault_export.py`.

## Decisions

- Flit owns `.md` only. A note is its exact raw UTF-8 bytes (CRLF and BOM preserved), a vault-relative POSIX path, and `content_sha256`.
- Each note has a permanent client-generatable ULID `file_id`. File IDs are unique across the account, so file routes do not include the vault. Renames change `path` only. Paths are unique per vault case-insensitively.
- An account may own several vaults. A vault has a single owner. Vault and file routes are login-JWT and owner-scoped.
- The default vault is the owner's oldest vault. Creating a note without `vault_id` uses that vault. If the owner has no vault, Flit creates one named `Notes`.
- `pinned` is a DB flag on `vault_files`, default false. It is never written to Markdown or frontmatter.
- `color` is a DB-only nullable hue `0-359` on `vault_files`. Null means no color. It is never written to Markdown or frontmatter. The old notes table stored color as a free-form string; this API uses an integer hue.
- Delete is permanent. The `vault_files` row is removed. A `sync_events` tombstone remains.
- Links, tags, and typed relationships are derived indexes rebuilt on write.
- Link resolution: exact vault path, then unique filename stem, then alias.
- Typed relationships live in frontmatter: `follows`, `contradicts`, `supports`, `similar_to`, `references`, `related`. `follows: ["[[X]]"]` means this note comes after X.
- Tags: frontmatter `tags` and inline `#tags`. `#project` matches `#project/flit`.
- Frontmatter patches never re-dump YAML.
- Agent edits are `file_suggestions` until accepted. Accept writes through the normal file path. Accepting an insert or delete re-anchors the other pending suggestions on that file and updates their `base_sha256`. A pending suggestion on a deleted line is dropped. A direct PUT does not remap lines; the expected-text check decides staleness. If the expected line no longer matches, the suggestion is dropped and the result is `stale`. Listing also drops stale rows.

### Follows labels in the old export

```python
# `follows: ["[[X]]"]` on a note means this note comes after X.
# "Follows from [[X]]" on note A means A follows X.
# "Follows to [[Y]]" on note A means Y follows A.
EXPORT_FOLLOWS_FROM_MEANS_NOTE_FOLLOWS_TARGET = True
EXPORT_FOLLOWS_TO_MEANS_TARGET_FOLLOWS_NOTE = True
```

## HTTP API

All routes require a login JWT. A user only sees their own vaults.

| Method | Path | Purpose |
|--------|------|---------|
| GET/POST | `/api/v1/vaults` | List / create |
| PATCH/DELETE | `/api/v1/vaults/{vault_id}` | Rename / delete vault |
| POST | `/api/v1/vaults/{vault_id}/import` | Import an old export ZIP |
| GET | `/api/v1/files` | List the owner's notes; optional `vault_id`, `tag`, `pinned=true`. Ordered pinned first, then most recently updated. Items include `updated_at` and `tags` |
| POST | `/api/v1/files?path=` | Create from raw Markdown; optional `vault_id`, `file_id`, and `follows` |
| GET/PUT/PATCH/DELETE | `/api/v1/files/{file_id}` | Read, write raw Markdown, PATCH `{path}`, `{pinned}`, and/or `{color}`, delete |
| GET | `/api/v1/files/{file_id}/links` | Outgoing links, backlinks, relationships and inverses |
| GET | `/api/v1/files/{file_id}/suggestions` | Pending suggestions; stale rows are dropped |
| GET | `/api/v1/search?q=` | Keyword search across vaults; optional `vault_id` |
| POST | `/api/v1/suggestions/{id}/accept` | Apply a suggestion |
| POST | `/api/v1/suggestions/{id}/reject` | Drop a suggestion |
| GET | `/api/v1/tags` | Tag counts; optional `vault_id` |
| PATCH | `/api/v1/tags/{tag}` | Rename a frontmatter tag; `{name}`; optional `vault_id`. `{tag}` is a path converter so `/` is allowed |
| DELETE | `/api/v1/tags/{tag}` | Remove a frontmatter tag; optional `vault_id` |

Write accepts optional `base_sha256`. A mismatch returns 409.

## MCP tools

| Tool | Scope | Purpose |
|------|-------|---------|
| `search` | read | Keyword search |
| `read` | read | Read by `file_id` or `path` |
| `links` | read | Links and relationships |
| `review` | read to list; apply to accept/reject | Suggestion review |
| `suggest_edit` | propose; `apply: true` needs apply | Propose or immediately apply a line edit |
| `create_note` | apply | Create a note; optional `follows` writes `follows: ["[[target]]"]` on the new note |

MCP initialize `instructions` lists the user's vaults, marks the default, then appends the guidance from `skills/flit/SKILL.md`. `create_note` takes optional `vault` as an id or exact name and otherwise uses the default vault. With `follows`, the new note uses the followed note's vault unless `vault` is given. Search, read, and links include `vault_id` and vault name. There is no delete tool.

`POST /api/v1/files?path=` with `follows={file_id}` creates the note in the followed note's vault unless `vault_id` is given, and writes the same `follows` frontmatter.

Suggestion list items are `{id, file_id, op, line, expected, new_text, base_sha256, created_by, created_by_name}`. `created_by_name` is the API key name or OAuth client name.

Not in this layer: sync endpoints, attachments, embeddings, semantic search.

## Schema

| Table | Role |
|-------|------|
| `vaults` | ULID id, owner `user_id`, name, per-vault `last_seq` |
| `vault_files` | Current `.md` head, including DB-only `pinned` and `color` |
| `file_revisions` | Append-only snapshots |
| `file_suggestions` | Pending line edits |
| `note_links` | Parsed links |
| `note_relationships` | Derived typed edges |
| `note_tags` | Display tag plus `tag_lower` |
| `sync_events` | Per-vault change feed for a later sync API |
