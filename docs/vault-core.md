# Vault storage core

Foundation for storing Obsidian-style Markdown vaults beside the current `/v1` notes API. Existing routes, models, and tables are unchanged. There are no new public HTTP routes on this layer.

## Decisions

- Flit owns `.md` only. A note is its exact raw UTF-8 bytes (CRLF and BOM preserved), a vault-relative POSIX path, and `content_sha256`. No size or count ceilings.
- Each note has a permanent client-generatable ULID `file_id`. Renames change `path` only. Paths are unique per vault case-insensitively (`path_lower`).
- An account may own several vaults. A vault has a single owner (`user_id`).
- Delete is permanent. The `vault_files` row is removed. Other devices learn about the deletion from a `sync_events` tombstone (`event_type = delete`).
- Dropped from the new model: note `type`, pin, colour, status. Categories become Obsidian `tags`.
- Links, tags, and typed relationships are derived indexes rebuilt on write. Note text is never rewritten except when Flit itself renames a file (wikilinks in other notes are patched) or when importing an old export ZIP.
- Link resolution: exact vault path, then unique filename stem, then alias. Unresolved links keep `target_file_id = NULL` and are re-resolved when a matching file is created or renamed.
- Typed relationships live only in frontmatter list properties with plain keys: `follows`, `contradicts`, `supports`, `similar_to`, `references`, `related`. Example: `follows: ["[[Sync design]]"]`. Only wikilink values count. Inverses are derived. Multiple types between the same pair are allowed. Deleted targets stay as unresolved index rows.
- `follows: ["[[X]]"]` on a note means this note comes after X. Append creates note B after A and writes that property on B.
- Tags: frontmatter `tags` and inline `#tags`. Headings, hex colours, URL fragments, and code are skipped. Matching is case-insensitive; display case is kept. `#project` matches `#project/flit`.
- Frontmatter patches never re-dump YAML. Only the target key is rewritten.
- Old `GET /vault/markdown-export` ZIPs can be imported with `service.vault_import.import_markdown_export_zip` or `scripts/import_vault_export.py`.

### Follows labels in the old export

The exporter labels `note_a` **Follows to** and `note_b` **Follows from**. The old web append flow stores `FOLLOWS_ON(note_a=A, note_b=B)` when B is created after A, so `note_a` is the earlier note.

```python
# `follows: ["[[X]]"]` on a note means this note comes after X.
# "Follows from [[X]]" on note A means A follows X.
# "Follows to [[Y]]" on note A means Y follows A.
EXPORT_FOLLOWS_FROM_MEANS_NOTE_FOLLOWS_TARGET = True
EXPORT_FOLLOWS_TO_MEANS_TARGET_FOLLOWS_NOTE = True
```

Import writes `follows` only on the later note.

## Schema

| Table | Role |
|-------|------|
| `vaults` | ULID id, owner `user_id`, name, per-vault `last_seq` |
| `vault_files` | Current `.md` head: `file_id`, path, `path_lower`, rev, hash, `raw_bytes` |
| `file_revisions` | Append-only snapshots keyed by `(file_id, rev)` |
| `note_links` | Wikilinks, embeds, Markdown links, bare http(s) URLs |
| `note_relationships` | Derived typed edges; `target_file_id` nullable; no `origin` column |
| `note_tags` | Display tag plus `tag_lower`; origin `frontmatter` or `inline` |
| `sync_events` | Per-vault `seq`; `upsert` / `rename` / `delete` |

Out of scope here: sync HTTP API, MCP, attachments/BlobStore, embeddings, proposals, clients, dropping old tables.

## Services

- `service.vault_files` — create vault, put/rename/delete file, append note
- `service.vault_index` — reindex, re-resolve, tag prefix query, `followed_by`
- `service.vault_parse` — links, tags, relationships, frontmatter read
- `service.vault_frontmatter` — lossless key patches
- `service.vault_import` — export ZIP → vault
