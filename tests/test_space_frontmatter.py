"""Lossless frontmatter patcher."""

from __future__ import annotations

from service.space_frontmatter import (
    remove_frontmatter_key,
    replace_wikilink_targets,
    set_frontmatter_list,
)
from service.space_parse import parse_note


COMMENTED = """---
title: Keep me   # title comment
custom-owner: Johan   # preserved untouched
tags: [alpha, beta]
related:
  - "[[Other]]"
---
Body stays.
"""


def test_patch_preserves_comments_and_order():
    updated = set_frontmatter_list(COMMENTED, "follows", ["[[Earlier]]"])
    assert "title: Keep me   # title comment" in updated
    assert "custom-owner: Johan   # preserved untouched" in updated
    assert "tags: [alpha, beta]" in updated
    assert 'related:\n  - "[[Other]]"' in updated
    assert updated.index("title:") < updated.index("custom-owner:")
    assert updated.index("custom-owner:") < updated.index("tags:")
    parsed = parse_note(updated)
    assert parsed.relationships[0].link_target == "Earlier" or any(
        r.rel_type == "follows" and r.link_target == "Earlier" for r in parsed.relationships
    )
    assert "Body stays." in updated


def test_patch_flow_list_stays_flow():
    text = "---\ntags: [one, two]\n---\nX\n"
    updated = set_frontmatter_list(text, "tags", ["one", "two", "three"])
    assert "tags: [" in updated
    assert "three" in updated
    assert "Body" not in updated
    assert updated.endswith("X\n")


def test_patch_block_list_stays_block():
    text = "---\ntags:\n  - one\n  - two\n---\nX\n"
    updated = set_frontmatter_list(text, "tags", ["one", "two", "three"])
    assert "tags:\n  - one\n  - two\n  - three\n" in updated or (
        "tags:" in updated and "  - three" in updated
    )


def test_no_frontmatter_gets_block():
    updated = set_frontmatter_list("Hello\n", "follows", ["[[A]]"])
    assert updated.startswith("---\n")
    assert "follows:" in updated
    assert updated.endswith("Hello\n")


def test_empty_frontmatter():
    updated = set_frontmatter_list("---\n---\nHello\n", "follows", ["[[A]]"])
    assert "follows:" in updated
    assert updated.endswith("Hello\n")


def test_crlf_preserved():
    text = "---\r\ntitle: A\r\n---\r\nBody\r\n"
    updated = set_frontmatter_list(text, "follows", ["[[B]]"])
    assert "\r\n" in updated
    assert "\n" not in updated.replace("\r\n", "")
    assert updated.endswith("Body\r\n")


def test_remove_key_leaves_neighbors():
    text = "---\ntitle: A\nstatus: PUBLISHED\ncreated: x\n---\nB\n"
    updated = remove_frontmatter_key(text, "status")
    assert "status:" not in updated
    assert "title: A" in updated
    assert "created: x" in updated


def test_replace_wikilink_targets_keeps_alias_and_heading():
    text = "See [[Old Note|Alias]] and [[Old Note#Head]] and ![[Old Note]].\n"
    updated = replace_wikilink_targets(text, {"Old Note": "New Note"})
    assert "[[New Note|Alias]]" in updated
    assert "[[New Note#Head]]" in updated
    assert "![[New Note]]" in updated


def test_replace_wikilink_targets_skips_code():
    text = "See [[Old Note]]\n```\n[[Old Note]]\n```\nInline `[[Old Note]]`.\n"
    updated = replace_wikilink_targets(text, {"Old Note": "New Note"})
    assert "See [[New Note]]" in updated
    assert "```\n[[Old Note]]\n```" in updated
    assert "`[[Old Note]]`" in updated
