from pydantic import BaseModel, Field


class McpSpaceIds(BaseModel):
    space_ids: list[str] = Field(default_factory=list)
