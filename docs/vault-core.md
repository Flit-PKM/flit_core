# Vault storage

Flit stores Markdown vaults. The old notes, categories, relationships, sync, and markdown export/import APIs are gone. Import an old export ZIP with `POST /api/v1/vaults/{vault_id}/import` or `scripts/import_vault_export.py`.

## Decisions

- Flit owns `.md` only. A note is its exact raw UTF-8 bytes (CRLF and BOM preserved), a vault-relative POSIX path, and `content_sha256`.
- Each note has a permanent client-generatable ULID `file_id`. Renames change `path` only. Paths are unique per vault case-insensitively.
- An account may own several vaults. A vault has a single owner. Vault routes are login-JWT and owner-scoped.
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
| GET | `/api/v1/vaults/{vault_id}/files` | List files; `?path=` reads one file |
| GET/PUT/PATCH/DELETE | `/api/v1/vaults/{vault_id}/files/{file_id}` | Read, write raw Markdown, rename, delete |
| POST | `/api/v1/vaults/{vault_id}/files?path=` | Create; optional `file_id` |
| POST | `/api/v1/vaults/{vault_id}/files/{file_id}/append?path=` | Create a note that follows this one |
| GET | `/api/v1/vaults/{vault_id}/links/{file_id}` | Outgoing links, backlinks, relationships and inverses |
| GET | `/api/v1/vaults/{vault_id}/search?q=` | Keyword search |
| GET | `/api/v1/vaults/{vault_id}/suggestions?file_id=` | Pending suggestions; stale rows are dropped |
| POST | `/api/v1/vaults/{vault_id}/suggestions/{id}/accept` | Apply a suggestion |
| POST | `/api/v1/vaults/{vault_id}/suggestions/{id}/reject` | Drop a suggestion |
| POST | `/api/v1/vaults/{vault_id}/import` | Import an old export ZIP |

Write accepts optional `base_sha256`. A mismatch returns 409.

## MCP tools

| Tool | Scope | Purpose |
|------|-------|---------|
| `search` | read | Keyword search |
| `read` | read | Read by `file_id` or `path` |
| `links` | read | Links and relationships |
| `review` | read to list; apply to accept/reject | Suggestion review |
| `suggest_edit` | propose; `apply: true` needs apply | Propose or immediately apply a line edit |
| `create_note` | apply | Create a note |
| `append_note` | apply | Create a note that follows another |

`vault_id` defaults to the user's only vault. There is no delete tool.

Not in this layer: sync endpoints, attachments, embeddings, semantic search.

## Schema

| Table | Role |
|-------|------|
| `vaults` | ULID id, owner `user_id`, name, per-vault `last_seq` |
| `vault_files` | Current `.md` head |
| `file_revisions` | Append-only snapshots |
| `file_suggestions` | Pending line edits |
| `note_links` | Parsed links |
| `note_relationships` | Derived typed edges |
| `note_tags` | Display tag plus `tag_lower` |
| `sync_events` | Per-vault change feed for a later sync API |
