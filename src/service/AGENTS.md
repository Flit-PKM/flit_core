# AGENTS.md — src/service

Business logic for notes, sync, billing, OAuth, MCP tokens, purge, newsletters.

## File map

- `sync_v2.py` — connected-app note and graph push/pull
- `vault_markdown.py` — markdown ZIP export/import
- `note.py` / `note_persistence.py` — note CRUD; persistence keeps notesearch, versions, tags, and events in sync
- `billing.py` / `entitlement.py` — Dodo + access-code gating
- `oauth.py` / `mcp_oauth.py` — connected-app vs MCP token issuance
- `user_hard_delete.py` / `user_prune.py` / `purge.py` — destructive cleanup
- `newsletter_campaign.py` — admin mailing-list sends
- `email_template.py` — catalog + DB overrides for user transactional mail

## Invariants

- Note writes go through `note_persistence` (version snapshot, search, tag reconcile, events).
- Integrity conflicts use `begin_nested()`, not full `session.rollback()`.
- Newsletter: do not mark SENT when every recipient delivery fails.
- `hard_delete_user` must clear MCP tables on SQLite test DB (no CASCADE reliance).

## Prefer / avoid

- Prefer shared `utc.py` helpers over local `_utcnow` copies.
- Prefer `public_url.public_base_url` over importing it from `mcp_oauth`.
- Avoid new micro-files for one-liners; avoid a second entitlement wrapper layer.

## See also

- [../../AGENTS.md](../../AGENTS.md)
