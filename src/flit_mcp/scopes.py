from __future__ import annotations

NOTES_READ = "notes:read"
NOTES_PROPOSE = "notes:propose"
NOTES_APPLY = "notes:apply"

# Legacy alias stored on tokens during transition mapping
LEGACY_READ_WRITE = "read write"
LEGACY_READ = "read"

SCOPE_READ_ONLY = NOTES_READ
SCOPE_READ_PROPOSE = f"{NOTES_READ} {NOTES_PROPOSE}"
SCOPE_FULL = f"{NOTES_READ} {NOTES_PROPOSE} {NOTES_APPLY}"

SUPPORTED_SCOPES = frozenset({SCOPE_READ_ONLY, SCOPE_READ_PROPOSE, SCOPE_FULL})

# OAuth consent radio values
READ_SCOPE = SCOPE_READ_ONLY
READ_WRITE_SCOPE = SCOPE_FULL


def normalize_requested_scope(scope: str | None) -> str:
    if not scope or not scope.strip():
        return NOTES_READ
    raw = scope.strip()
    parts = raw.split()
    if NOTES_APPLY in parts:
        return f"{NOTES_READ} {NOTES_PROPOSE} {NOTES_APPLY}"
    if NOTES_PROPOSE in parts:
        return f"{NOTES_READ} {NOTES_PROPOSE}"
    if "write" in parts or raw == LEGACY_READ_WRITE:
        return f"{NOTES_READ} {NOTES_PROPOSE} {NOTES_APPLY}"
    return NOTES_READ


def parse_scopes(scopes: str) -> set[str]:
    parts = {p.strip() for p in scopes.replace(",", " ").split() if p.strip()}
    out: set[str] = set()
    if NOTES_READ in parts or LEGACY_READ in parts or not parts:
        out.add(NOTES_READ)
    if NOTES_PROPOSE in parts:
        out.add(NOTES_PROPOSE)
    if NOTES_APPLY in parts:
        out.add(NOTES_APPLY)
    if LEGACY_READ_WRITE.replace(" ", "") in scopes.replace(" ", "") or "write" in parts:
        out |= {NOTES_READ, NOTES_PROPOSE, NOTES_APPLY}
    if not out:
        out.add(NOTES_READ)
    return out


def scopes_allow_read(scopes: set[str]) -> bool:
    return NOTES_READ in scopes


def scopes_allow_propose(scopes: set[str]) -> bool:
    return NOTES_PROPOSE in scopes


def scopes_allow_apply(scopes: set[str]) -> bool:
    return NOTES_APPLY in scopes


def apply_restrictions(scopes: str) -> list[str]:
    """Notebook/tag apply grants encoded as apply:notebook=X tokens in scope string."""
    grants: list[str] = []
    for part in scopes.split():
        if part.startswith("apply:"):
            grants.append(part)
    return grants


def scope_display_label(scope: str) -> str:
    parsed = parse_scopes(normalize_requested_scope(scope))
    if NOTES_APPLY in parsed:
        return "Read, propose, and apply"
    if NOTES_PROPOSE in parsed:
        return "Read and propose"
    return "Read only"


def scope_display_description(scope: str) -> str:
    parsed = parse_scopes(normalize_requested_scope(scope))
    if NOTES_APPLY in parsed:
        return "Read notes, propose edits, and apply direct changes where permitted"
    if NOTES_PROPOSE in parsed:
        return "Read notes and propose edits for review"
    return "Read notes, search, and view changes"