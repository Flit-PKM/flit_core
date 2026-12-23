from __future__ import annotations

from pydantic import BaseModel, Field


class VaultMarkdownImportResult(BaseModel):
    notes_imported: int = Field(..., description="Number of notes inserted")
    relationships_imported: int = Field(..., description="Number of relationships created")
    relationships_skipped: int = Field(
        ..., description="Relationship lines that could not be applied"
    )
