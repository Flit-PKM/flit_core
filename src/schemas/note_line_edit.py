from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SlotKind = Literal["title", "line", "insert_after"]
LineEditOpName = Literal["replace", "delete", "insert_after"]
ReviewAction = Literal["list", "accept", "reject"]


class NoteLineEditRead(BaseModel):
    slot_kind: SlotKind
    anchor: int = Field(
        ...,
        description="Title uses -1. Line ops use 0-based line index. insert_after uses the accepted line to insert after (-1 = before first line).",
    )
    op: LineEditOpName
    expected: str = Field(
        ...,
        description="Accepted text that must still match: title, the target line, or the neighbor line for insert_after.",
    )
    new_text: str | None = Field(
        None,
        description="Replacement or inserted line. Null for delete.",
    )
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class NoteLineEditPropose(BaseModel):
    op: LineEditOpName
    expected: str
    new_text: str | None = None
    line: int | None = Field(
        None,
        description="0-based accepted line index for replace/delete.",
    )
    after_line: int | None = Field(
        None,
        description="Accepted line index to insert after; -1 inserts before the first line.",
    )
    target: Literal["title", "body"] = "body"


class NoteLineEditReview(BaseModel):
    action: ReviewAction = Field(
        default="list",
        description=(
            "accept or reject to apply pending splices. "
            'REST clients should list via GET /notes/{id}/edits, not action="list".'
        ),
    )
    slot_kind: SlotKind | None = Field(
        None,
        description="With accept/reject: both required to target one slot; omit both for all pending.",
    )
    anchor: int | None = Field(
        None,
        description="With accept/reject: pairs with slot_kind (-1 for title).",
    )


class NoteLineEditReviewListResponse(BaseModel):
    """Returned when review action is list (prefer GET /notes/{id}/edits instead)."""

    pending_count: int
    line_edits: list[NoteLineEditRead]


class NoteLineEditReviewResultResponse(BaseModel):
    """Note snapshot after accept or reject."""

    id: int
    version: int
    title: str
    content: str
    pending_count: int = Field(
        ...,
        description="Remaining pending edits after this accept/reject.",
    )
    line_edits: list[NoteLineEditRead] = Field(
        ...,
        description="Remaining pending edits (same order as GET /notes/{id}/edits).",
    )


NoteLineEditReviewResponse = (
    NoteLineEditReviewListResponse | NoteLineEditReviewResultResponse
)
