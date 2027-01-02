"""Parser checks for links, tags, relationships, and frontmatter."""

from __future__ import annotations

from service.space_parse import parse_note, rewrite_inline_tag, split_frontmatter


def test_split_frontmatter_lf_and_body():
    text = "---\ntitle: A\n---\nHello\n"
    inner, body, nl = split_frontmatter(text)
    assert inner == "title: A"
    assert body == "Hello\n"
    assert nl == "\n"


def test_split_frontmatter_crlf():
    text = "---\r\ntitle: A\r\n---\r\nHello\r\n"
    inner, body, nl = split_frontmatter(text)
    assert inner == "title: A"
    assert body == "Hello\r\n"
    assert nl == "\r\n"


def test_split_empty_frontmatter():
    inner, body, _nl = split_frontmatter("---\n---\nBody\n")
    assert inner == ""
    assert body == "Body\n"


def test_no_frontmatter():
    inner, body, _nl = split_frontmatter("# Just a note\n")
    assert inner is None
    assert body == "# Just a note\n"


def test_wikilinks_embeds_aliases_headings_blocks():
    text = (
        "See [[Note]], [[Folder/Note|Alias]], [[Note#Heading]], "
        "[[Note#^block-id]], ![[Note#Heading]], ![[image.png]].\n"
    )
    parsed = parse_note(text)
    kinds = [(lnk.link_kind, lnk.raw_target, lnk.subpath, lnk.alias) for lnk in parsed.links]
    assert ("wikilink", "Note", None, None) in kinds
    assert ("wikilink", "Folder/Note", None, "Alias") in kinds
    assert ("wikilink", "Note", "#Heading", None) in kinds
    assert ("wikilink", "Note", "#^block-id", None) in kinds
    assert ("embed", "Note", "#Heading", None) in kinds
    assert ("embed", "image.png", None, None) in kinds


def test_markdown_links_and_bare_urls():
    text = "Read [docs](Folder/Note.md) and [site](https://example.com/a) plus https://obsidian.md/x.\n"
    parsed = parse_note(text)
    kinds = {(lnk.link_kind, lnk.raw_target) for lnk in parsed.links}
    assert ("markdown", "Folder/Note.md") in kinds
    assert ("external_url", "https://example.com/a") in kinds
    assert ("external_url", "https://obsidian.md/x") in kinds


def test_links_inside_code_are_skipped():
    text = "Out [[Visible]]\n```\n[[Hidden]]\n```\nInline `[[AlsoHidden]]`.\n"
    parsed = parse_note(text)
    targets = [lnk.raw_target for lnk in parsed.links]
    assert targets == ["Visible"]


def test_inline_and_frontmatter_tags():
    text = "---\ntags:\n  - Project/Flit\n  - architecture\n---\nHello #sync/diff3 and #Project/Flit\n"
    parsed = parse_note(text)
    tags = {(t.tag, t.origin) for t in parsed.tags}
    assert ("Project/Flit", "frontmatter") in tags
    assert ("architecture", "frontmatter") in tags
    assert ("sync/diff3", "inline") in tags
    assert ("Project/Flit", "inline") in tags


def test_tag_edge_cases_skipped():
    text = (
        "# Heading is not a tag\n"
        "Color #fff and #ffffff and #ffffffff\n"
        "Url https://example.com/path#fragment\n"
        "```\n#incode\n```\n"
        "Inline `#notatag`\n"
        "Real #kept\n"
    )
    parsed = parse_note(text)
    inline = [t.tag for t in parsed.tags if t.origin == "inline"]
    assert inline == ["kept"]


def test_relationships_only_wikilink_values():
    text = (
        "---\n"
        "follows:\n"
        '  - "[[Earlier]]"\n'
        "  - plain text ignored\n"
        "related: [\"[[Other]]\", not-a-link]\n"
        "contradicts: just a string\n"
        "supports:\n"
        '  - "[[Helpful]]"\n'
        "---\n"
        "Body\n"
    )
    parsed = parse_note(text)
    rels = {(r.rel_type, r.link_target) for r in parsed.relationships}
    assert rels == {("follows", "Earlier"), ("related", "Other"), ("supports", "Helpful")}


def test_unicode_body_preserved_in_parse():
    text = "---\ntitle: Café\n---\nnaïve — 日本語\n"
    parsed = parse_note(text)
    assert "日本語" in parsed.body
    assert parsed.frontmatter["title"] == "Café"


def test_rewrite_inline_tag_rename_and_skip_protected():
    text = (
        "---\ntags: [project]\n---\n"
        "See #project and #project/flit and #projecting.\n"
        "# Heading #project\n"
        "```\n#project\n```\n"
        "Inline `#project`.\n"
        "Url https://example.com/path#project\n"
        "Link [x](#project) and [[Note#project]].\n"
    )
    renamed = rewrite_inline_tag(text, "project", "work")
    assert "See #work and #work/flit and #projecting." in renamed
    assert "# Heading #project" in renamed
    assert "```\n#project\n```" in renamed
    assert "Inline `#project`." in renamed
    assert "https://example.com/path#project" in renamed
    assert "[x](#project)" in renamed
    assert "[[Note#project]]" in renamed
    assert "tags: [project]" in renamed


def test_rewrite_inline_tag_delete_to_plain():
    text = "Keep #project and #project/flit.\n"
    deleted = rewrite_inline_tag(text, "project", None)
    assert deleted == "Keep project and #project/flit.\n"
