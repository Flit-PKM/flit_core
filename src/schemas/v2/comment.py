from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CommentCreateV2(BaseModel):
    note_id: str
    body: str = Field(..., min_length=1)
    anchor: dict[str, Any] | None = None
    reply_to: str | None = None


class CommentUpdateV2(BaseModel):
    body: str | None = Field(None, min_length=1)
    resolved: bool | None = None


class CommentReadV2(BaseModel):
    id: str
    note_id: str
    body: str
    author: str
    resolved: bool
    thread_id: str | None
    anchor: dict[str, Any] | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
