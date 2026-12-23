from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class NoteCreateV2(BaseModel):
    body: str = Field(..., min_length=1)


class NoteUpdateV2(BaseModel):
    body: str = Field(..., min_length=1)
    base_version: int | None = None


class NoteReadV2(BaseModel):
    id: str
    user_id: int
    title: str
    body: str
    version: int
    updated_by: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class NoteListItemV2(BaseModel):
    id: str
    title: str
    snippet: str
    version: int
    status: str
    updated_at: datetime