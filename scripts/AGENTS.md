# AGENTS.md — scripts

CLI wrappers around services (grant superuser, import vault export).

## Prefer / avoid

- Prefer calling `service.*` rather than reimplementing deletes/authz.
- `grant_superuser.py` uses `DATABASE_URL` or falls back to `.env` via `config.settings` — keep it thin.

## See also

- [../docs/superuser.md](../docs/superuser.md) — bootstrap first admin
- [../AGENTS.md](../AGENTS.md)
