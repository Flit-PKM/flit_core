"""ULID string identifiers for v2 entities."""

from __future__ import annotations

from ulid import ULID


def new_id() -> str:
    return str(ULID())


# Length of canonical ULID string form (Crockford base32).
ULID_LEN = 26