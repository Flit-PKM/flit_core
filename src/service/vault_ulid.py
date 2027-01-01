"""ULID helpers. Clients may generate file_id values in the same format."""

from __future__ import annotations

import os
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_SET = frozenset(_CROCKFORD)


def new_ulid() -> str:
    ts_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ts_ms << 80) | rand
    chars: list[str] = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def normalize_ulid(value: str) -> str:
    text = value.strip().upper()
    if len(text) != 26 or any(ch not in _CROCKFORD_SET for ch in text):
        raise ValueError("file_id must be a 26-character ULID")
    return text
