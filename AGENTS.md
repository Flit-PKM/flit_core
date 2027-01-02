# AGENTS.md — flit_core

## How to run and test

```bash
uv sync --extra dev
cp .env.example .env   # set SECRET_KEY + DB
uv run alembic upgrade head
uv run python -m main
uv run pytest tests -q
```

## Principles

- YAGNI; reuse existing helpers; no new deps if avoidable; deletion over abstraction.
- Clean breaks over legacy shims; when breaking, say what to wipe/reconfigure.
- Single-process assumptions are real today (plans cache, MCP rate limit, email cooldowns).

## Architecture map

| Layer | Path | Role |
|-------|------|------|
| Bootstrap | `src/main.py` | App, middleware, routers |
| Config | `src/config.py` | pydantic-settings |
| Auth | `src/auth/` | Login JWT, passwords, deps |
| Routes | `src/routes/` | HTTP `/api/*`, `/api/v1/spaces`, `/api/v1/files`, `/api/v1/search` |
| Services | `src/service/` | Business logic |
| Models/schemas | `src/models/`, `src/schemas/` | ORM + Pydantic |
| MCP | `src/flit_mcp/` | MCP server, OAuth AS, API keys |
| Migrations | `alembic/` | Schema history |
| Tests | `tests/` | Async pytest + in-memory SQLite |

God modules (extend carefully / split when touching): `service/billing.py`, `service/mcp_oauth.py`.

## Gotchas

- No default superuser; bootstrap with `scripts/grant_superuser.py` after a user registers ([docs/superuser.md](docs/superuser.md)).
- Login JWT `sub` is **email**; OAuth/MCP token `sub` is **user_id** — do not mix deps.
- Connected-app OAuth access tokens require an active DB row (not JWT-only).
- MCP CORS may reflect Origin without credentials; Bearer auth is required for data.
- Public subscribe/unsubscribe/feedback require Turnstile.
- Space notes are raw UTF-8 `.md` bytes. File IDs are account-unique; per-file routes are `/api/v1/files/{file_id}`. `pinned` and `color` are DB-only. Derived links/tags/relationships/embeddings rebuild on write. Delete removes the file row and leaves a `sync_events` tombstone.
- MCP tiers: `read` < `propose` < `apply`. Connected-app connect exchange: `read` or `apply` only. Suggestions stay off the Markdown file until accept.
- Existing DBs that still have `notes` / `categories` / `relationships` / `note_categories` / `note_line_edits` / `notesearch` lose those tables on `alembic upgrade head`. Import old export ZIPs into a space.

## Index

- [src/service/AGENTS.md](src/service/AGENTS.md)
- [src/auth/AGENTS.md](src/auth/AGENTS.md)
- [src/flit_mcp/AGENTS.md](src/flit_mcp/AGENTS.md)
- [tests/AGENTS.md](tests/AGENTS.md)
- [alembic/AGENTS.md](alembic/AGENTS.md)
- [scripts/AGENTS.md](scripts/AGENTS.md)
- [docs/AGENTS.md](docs/AGENTS.md)
- [docs/space-core.md](docs/space-core.md)
