# AGENTS.md — src/service

Business logic for spaces, billing, OAuth, MCP tokens, newsletters.

## File map

- `space_*.py` — space files, parse/index, search, suggestions, export ZIP import
- `billing.py` / `entitlement.py` — Dodo + access-code gating (`has_entitlement`)
- `oauth.py` / `mcp_oauth.py` — connected-app vs MCP token issuance
- `user_hard_delete.py` / `user_prune.py` — destructive cleanup
- `newsletter_campaign.py` — admin mailing-list sends
- `email_template.py` — catalog + DB overrides for user transactional mail

## Invariants

- Integrity conflicts use `begin_nested()`, not full `session.rollback()`.
- Newsletter: do not mark SENT when every recipient delivery fails.
- `hard_delete_user` must clear MCP and space tables on SQLite test DB (no CASCADE reliance).
- Space file delete removes the `space_files` row and writes a `sync_events` tombstone.
- Space writes lock the space row before allocating `last_seq`.
- Suggestions are pending until accept; accept re-anchors remaining suggestions on that file. Stale expected lines are dropped on list and accept. Direct body writes do not remap lines. A write that changes frontmatter line count while the body line count stays the same shifts pending body suggestions.

## Prefer / avoid

- Prefer shared `utc.py` helpers over local `_utcnow` copies.
- Prefer `public_url.public_base_url` over importing it from `mcp_oauth`.

## See also

- [../../AGENTS.md](../../AGENTS.md)
