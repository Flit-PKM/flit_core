# Superuser (admin) bootstrap

**Superuser** is the admin role in Flit Core. It is stored in the `superusers` table (not a flag on registration). There is no seeded or default superuser after `alembic upgrade head`.

Superusers can use:

- `/api/admin/*` — dashboard stats, newsletters, email templates, outbound webhooks
- `/api/users/*` — list users, prune stale accounts, grant/revoke superuser
- Superuser-only feedback, access-code, and related routes

Normal users use `/api/user` for their own profile only.

## First superuser on a new install

1. Run migrations and start the app (or register while it is down only if you insert users another way).
2. **Register** via `POST /api/auth/register` or the Flit web UI. Registration does not assign superuser.
3. From project root, grant superuser with **`scripts/grant_superuser.py`** (with `.env` configured like for `alembic upgrade head`):

```bash
uv run python scripts/grant_superuser.py you@example.com
```

Replace the identifier with a user id (`42`) if you prefer. The CLI uses **`DATABASE_URL`** from the environment when set; otherwise it loads **`.env`** and builds the URL from `DB_*` (same as the app). Do **not** paste documentation placeholders such as `postgresql+asyncpg://...` — that is not a valid host and fails with an `idna` error.

Optional explicit URL (password special characters should be percent-encoded):

```bash
DATABASE_URL='postgresql://USER:PASS@localhost:5432/flit' \
  uv run python scripts/grant_superuser.py you@example.com
```

The script accepts `postgres://` or `postgresql://` and normalizes to `postgresql+asyncpg://`.

## Additional superusers

An existing superuser can call:

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/users/{user_id}/superuser` | Grant superuser |
| `DELETE` | `/api/users/{user_id}/superuser` | Revoke superuser |

Both require `Authorization: Bearer` with a superuser JWT (login JWT `sub` is email; use the normal auth login flow).

## Related docs

- [admin-webhooks.md](admin-webhooks.md) — outbound monitoring webhooks (superuser API)
- [email-templates.md](email-templates.md) — editable transactional email templates (superuser API)