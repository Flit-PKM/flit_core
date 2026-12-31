from __future__ import annotations

READ_SCOPE = "read"
PROPOSE_SCOPE = "propose"
APPLY_SCOPE = "apply"

SUPPORTED_SCOPES = frozenset({READ_SCOPE, PROPOSE_SCOPE, APPLY_SCOPE})

_SCOPE_RANK = {
    READ_SCOPE: 0,
    PROPOSE_SCOPE: 1,
    APPLY_SCOPE: 2,
}


def is_valid_stored_scope(scopes_raw: str) -> bool:
    """True if the DB-stored tier is one of read, propose, apply (empty counts as read)."""
    raw = (scopes_raw or "").strip()
    if not raw:
        return True
    return raw in SUPPORTED_SCOPES


def scope_tier(scopes_raw: str) -> str:
    """Return the effective MCP tier: read, propose, or apply."""
    raw = (scopes_raw or "").strip()
    if not raw:
        return READ_SCOPE
    if raw not in SUPPORTED_SCOPES:
        raise ValueError(
            f"unsupported scope {raw!r}; revoke and re-authorize with "
            f"{', '.join(sorted(SUPPORTED_SCOPES))}"
        )
    return raw


def normalize_requested_scope(scope: str | None) -> str:
    """Map OAuth/API scope parameter to a stored tier string."""
    if not scope or not scope.strip():
        return READ_SCOPE
    parts = scope.strip().split()
    best = READ_SCOPE
    best_rank = -1
    for part in parts:
        if part not in SUPPORTED_SCOPES:
            raise ValueError(
                f"scope must be one of: {', '.join(sorted(SUPPORTED_SCOPES))}"
            )
        rank = _SCOPE_RANK[part]
        if rank > best_rank:
            best_rank = rank
            best = part
    return best


def tier_includes(granted_raw: str, required: str) -> bool:
    granted = scope_tier(granted_raw)
    return _SCOPE_RANK[granted] >= _SCOPE_RANK[required]


def parse_scopes(scopes: str) -> set[str]:
    """Expand a stored tier into the capability flags it includes."""
    tier = scope_tier(scopes)
    flags = {READ_SCOPE}
    if _SCOPE_RANK[tier] >= _SCOPE_RANK[PROPOSE_SCOPE]:
        flags.add(PROPOSE_SCOPE)
    if _SCOPE_RANK[tier] >= _SCOPE_RANK[APPLY_SCOPE]:
        flags.add(APPLY_SCOPE)
    return flags


def scope_display_label(scope: str) -> str:
    tier = scope_tier(scope)
    return {
        READ_SCOPE: "Read",
        PROPOSE_SCOPE: "Propose",
        APPLY_SCOPE: "Apply",
    }[tier]


def scope_display_description(scope: str) -> str:
    tier = scope_tier(scope)
    return {
        READ_SCOPE: "Search and read notes; list pending edits (no mutations).",
        PROPOSE_SCOPE: "Read plus propose line edits (pending until someone applies).",
        APPLY_SCOPE: (
            "Read, propose, create and delete notes, and accept or reject pending edits."
        ),
    }[tier]