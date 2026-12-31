from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class LineEditSlot(StrEnum):
    TITLE = "title"
    LINE = "line"
    INSERT_AFTER = "insert_after"


class LineEditOp(StrEnum):
    REPLACE = "replace"
    DELETE = "delete"
    INSERT_AFTER = "insert_after"


class NoteLineEdit(Base):
    """One pending splice per note slot (title, line, or insert-after anchor)."""

    __tablename__ = "note_line_edits"
    __table_args__ = (
        UniqueConstraint(
            "note_id",
            "slot_kind",
            "anchor",
            name="uq_note_line_edits_note_id_slot_kind_anchor",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    note_id: Mapped[int] = mapped_column(
        ForeignKey("notes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slot_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    anchor: Mapped[int] = mapped_column(nullable=False)
    op: Mapped[str] = mapped_column(String(20), nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False)
    new_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False, onupdate=func.now()
    )
