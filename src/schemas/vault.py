from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class VaultCreate(BaseModel):
    name: str = Field(min_length=1)


class VaultRename(BaseModel):
    name: str = Field(min_length=1)


class VaultRead(BaseModel):
    id: str
    name: str
    last_seq: int
    created_at: datetime

    model_config = {"from_attributes": True}


class VaultFileListItem(BaseModel):
    id: str
    vault_id: str
    path: str
    content_sha256: str
    rev: int
    byte_size: int
    pinned: bool
    color: int | None
    updated_at: datetime
    tags: list[str]

    model_config = {"from_attributes": True}


class VaultFileRead(VaultFileListItem):
    content: str


class VaultFilePatch(BaseModel):
    path: str | None = Field(default=None, min_length=1)
    pinned: bool | None = None
    color: int | None = Field(default=None, ge=0, le=359)


class VaultTagCount(BaseModel):
    tag: str
    count: int


class VaultTagRename(BaseModel):
    name: str = Field(min_length=1)


class VaultLinkRead(BaseModel):
    link_kind: str
    raw_target: str
    target_file_id: str | None
    subpath: str | None
    alias: str | None
    origin: str
    source_file_id: str


class VaultRelationshipRead(BaseModel):
    id: str
    rel_type: str
    source_file_id: str | None
    target_file_id: str | None
    raw_target: str


class VaultLinksRead(BaseModel):
    outgoing: list[VaultLinkRead]
    backlinks: list[VaultLinkRead]
    relationships: list[VaultRelationshipRead]
    inverse_relationships: list[VaultRelationshipRead]


class VaultSearchHit(BaseModel):
    file_id: str
    vault_id: str
    vault_name: str
    path: str
    content_sha256: str
    title: str


class VaultImportResult(BaseModel):
    file_ids: list[str]
    imported: int


class VaultSuggestionRead(BaseModel):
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


class VaultSuggestionResult(BaseModel):
    status: str
    id: str
    file_id: str | None = None
    content_sha256: str | None = None
