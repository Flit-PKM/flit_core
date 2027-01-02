from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class SpaceCreate(BaseModel):
    name: str = Field(min_length=1)


class SpaceRename(BaseModel):
    name: str = Field(min_length=1)


class SpaceRead(BaseModel):
    id: str
    name: str
    last_seq: int
    created_at: datetime

    model_config = {"from_attributes": True}


class SpaceFileListItem(BaseModel):
    id: str
    space_id: str
    path: str
    content_sha256: str
    rev: int
    byte_size: int
    pinned: bool
    color: int | None
    updated_at: datetime
    tags: list[str]

    model_config = {"from_attributes": True}


class SpaceFileRead(SpaceFileListItem):
    content: str


class SpaceFilePatch(BaseModel):
    path: str | None = Field(default=None, min_length=1)
    pinned: bool | None = None
    color: int | None = Field(default=None, ge=0, le=359)


class SpaceTagCount(BaseModel):
    tag: str
    count: int


class SpaceTagRename(BaseModel):
    name: str = Field(min_length=1)


class SpaceLinkRead(BaseModel):
    link_kind: str
    raw_target: str
    target_file_id: str | None
    subpath: str | None
    alias: str | None
    origin: str
    source_file_id: str


class SpaceRelationshipRead(BaseModel):
    id: str
    rel_type: str
    source_file_id: str | None
    target_file_id: str | None
    raw_target: str


class SpaceLinksRead(BaseModel):
    outgoing: list[SpaceLinkRead]
    backlinks: list[SpaceLinkRead]
    relationships: list[SpaceRelationshipRead]
    inverse_relationships: list[SpaceRelationshipRead]


class SpaceSearchHit(BaseModel):
    file_id: str
    space_id: str
    space_name: str
    path: str
    content_sha256: str
    title: str
    preview: str
    tags: list[str]


class SpaceImportResult(BaseModel):
    file_ids: list[str]
    imported: int


class SpaceSuggestionRead(BaseModel):
    id: str
    file_id: str
    op: str
    line: int
    expected: str
    new_text: str | None
    base_sha256: str
    created_by: str
    created_by_name: str | None = None

    model_config = {"from_attributes": True}


class SpaceSuggestionResult(BaseModel):
    status: str
    id: str
    file_id: str | None = None
    content_sha256: str | None = None
