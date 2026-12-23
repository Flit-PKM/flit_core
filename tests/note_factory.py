"""Helpers for constructing Note rows in tests."""

from ids import new_id
from models.note import Note
from service.note_markdown import compose_note_body


def make_test_note(**kwargs) -> Note:
    body = kwargs.pop("body", None)
    title = kwargs.pop("title", "Test Note")
    if body is None:
        content = kwargs.pop("content", "Test content")
        body = compose_note_body(markdown_body=content, title=title, status="draft")
    note_id = kwargs.pop("id", new_id())
    return Note(
        id=note_id,
        title=title,
        body=body,
        version=kwargs.pop("version", 1),
        updated_by=kwargs.pop("updated_by", "user"),
        **kwargs,
    )