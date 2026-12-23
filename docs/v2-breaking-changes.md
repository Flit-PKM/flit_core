# Flit v2 breaking changes

## Database

- Existing PKM rows are migrated in place by `v2_pkm_004`. The revision reads the live v1 integer tables, mints ULID ids, and copies notes, categories, links, and relationships. Users, billing, connected apps, and other non-PKM tables stay.
- Back up the database before upgrade. Note and category IDs become **ULID strings**, so clients must drop integer `core_id` maps and resync.
- Notes store a single **`body`** (YAML frontmatter + markdown), not separate `title`/`content`/`type` columns for MCP. Live notes become `status: draft`; soft-deleted notes become `status: archived`. `type`, `pinned`, and `color` are copied into frontmatter once.

## HTTP API removed

- `/api/notes`, `/api/sync/*` (v1 compare/push)
- `/api/vault/markdown-export`, `/api/vault/markdown-import` (replaced by `/api/v2/vault/markdown-export` and `/api/v2/vault/markdown-import`)
- v1 `/api/categories`, `/api/relationships`, and `/api/note-categories` (integer ids)

## HTTP API added

- `/api/v2/notes`, `/api/v2/proposals`, `/api/v2/comments`, `/api/v2/events`
- `/api/v2/categories`, `/api/v2/relationships`, `/api/v2/note-categories`
- `/api/v2/vault/markdown-export`, `/api/v2/vault/markdown-import`
- `/api/v2/sync/notes/push`, `/api/v2/sync/notes`, `/api/v2/sync/events`
- `/api/v2/sync/categories`, `/api/v2/sync/categories/push`
- `/api/v2/sync/relationships`, `/api/v2/sync/relationships/push`
- `/api/v2/sync/note-categories`, `/api/v2/sync/note-categories/push`

## MCP

- Six tools only: `search`, `read`, `write`, `comment`, `changes`, `review`
- Scopes: `notes:read`, `notes:propose`, `notes:apply` (OAuth consent maps read-only vs full)

## Connected apps

- Use **sync v2** pull/push for notes, categories, relationships, and note-category links. Re-pair and reset local IDs to ULIDs. v1 compare endpoints are gone.
