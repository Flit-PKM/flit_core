from __future__ import annotations

from pydantic import BaseModel, Field


class ProposalRejectV2(BaseModel):
    user_note: str | None = None


class ProposalAcceptEditedV2(BaseModel):
    body: str = Field(..., min_length=1)