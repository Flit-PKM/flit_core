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
| POST | `/api/v1/vaults/{vault_id}/import` | Import an old export ZIP |

Write accepts optional `base_sha256`. A mismatch returns 409.

Not in this layer: sync endpoints, MCP vault tools, attachments, embeddings, semantic search.

## Schema

| Table | Role |
|-------|------|
| `vaults` | ULID id, owner `user_id`, name, per-vault `last_seq` |
| `vault_files` | Current `.md` head |
| `file_revisions` | Append-only snapshots |
| `note_links` | Parsed links |
| `note_relationships` | Derived typed edges |
| `note_tags` | Display tag plus `tag_lower` |
| `sync_events` | Per-vault change feed for a later sync API |
