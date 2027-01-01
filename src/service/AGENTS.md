# AGENTS.md — src/service

Business logic for notes, sync, billing, OAuth, MCP tokens, purge, newsletters.

## File map

- `sync.py` — compare/push for notes/categories/relationships/note_categories
- `note.py` / `note_persistence.py` — note CRUD; persistence keeps notesearch in sync
- `note_line_edit.py` — pending single-line splices; accept applies them to accepted markdown
- `billing.py` / `entitlement.py` — Dodo + access-code gating
- `oauth.py` / `mcp_oauth.py` — connected-app vs MCP token issuance
- `user_hard_delete.py` / `user_prune.py` / `purge.py` — destructive cleanup
- `newsletter_campaign.py` — admin mailing-list sends
- `email_template.py` — catalog + DB overrides for user transactional mail
- `vault_*.py` — Markdown vault storage, parse/index, export ZIP import (no HTTP routes yet)

## Invariants

- Soft-delete note → soft-delete relationships (API and sync) and drop pending line edits.
- Human/sync title or content writes drop stale pending line edits (survivors keep matching `expected`); delete still clears all.
- Integrity conflicts use `begin_nested()`, not full `session.rollback()`.
- Newsletter: do not mark SENT when every recipient delivery fails.
- `hard_delete_user` must clear MCP tables on SQLite test DB (no CASCADE reliance).
- Vault file delete removes the `vault_files` row and writes a `sync_events` tombstone; derived indexes are rebuilt from note bytes.

## Prefer / avoid

- Prefer shared `utc.py` helpers over local `_utcnow` copies.
- Prefer `public_url.public_base_url` over importing it from `mcp_oauth`.
- Avoid new micro-files for one-liners; avoid a second entitlement wrapper layer.

## See also

- [../../AGENTS.md](../../AGENTS.md)
