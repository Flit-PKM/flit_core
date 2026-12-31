# AGENTS.md — scripts

CLI wrappers around services (purge, repair relationships, grant superuser).

## Prefer / avoid

- Prefer calling `service.*` rather than reimplementing deletes/authz.
- `grant_superuser.py` uses `DATABASE_URL` or falls back to `.env` via `config.settings` — keep it thin.

## See also

- [../docs/superuser.md](../docs/superuser.md) — bootstrap first admin
- [../AGENTS.md](../AGENTS.md)
