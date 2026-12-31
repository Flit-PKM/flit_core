"""MCP scope tiers: read < propose < apply."""

import pytest

from flit_mcp.scopes import (
    APPLY_SCOPE,
    PROPOSE_SCOPE,
    READ_SCOPE,
    is_valid_stored_scope,
    normalize_requested_scope,
    scope_tier,
    tier_includes,
)


def test_normalize_three_tiers():
    assert normalize_requested_scope(None) == READ_SCOPE
    assert normalize_requested_scope("read") == READ_SCOPE
    assert normalize_requested_scope("propose") == PROPOSE_SCOPE
    assert normalize_requested_scope("apply") == APPLY_SCOPE


def test_normalize_oauth_space_separated_scopes_to_highest_tier():
    assert normalize_requested_scope("read propose apply") == APPLY_SCOPE
    assert normalize_requested_scope("read propose") == PROPOSE_SCOPE
    assert normalize_requested_scope("read  apply") == APPLY_SCOPE


def test_normalize_rejects_obsolete_read_write():
    with pytest.raises(ValueError, match="scope must be one of"):
        normalize_requested_scope("read write")


def test_tier_includes_cumulative():
    assert tier_includes("read", READ_SCOPE)
    assert not tier_includes("read", PROPOSE_SCOPE)
    assert not tier_includes("read", APPLY_SCOPE)

    assert tier_includes("propose", READ_SCOPE)
    assert tier_includes("propose", PROPOSE_SCOPE)
    assert not tier_includes("propose", APPLY_SCOPE)

    assert tier_includes("apply", APPLY_SCOPE)


def test_obsolete_stored_scope_rejected():
    assert not is_valid_stored_scope("read write")
    with pytest.raises(ValueError, match="unsupported scope"):
        scope_tier("read write")