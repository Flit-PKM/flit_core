from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.dependencies import get_current_active_user
from config import settings
from database.session import get_async_session
from exceptions import NotFoundError, ValidationError
from models.user import User
from schemas.mcp_api_key import McpApiKeyCreate, McpApiKeyCreated, McpApiKeyRead
from schemas.mcp_space_grant import McpSpaceIds
from service.entitlement import require_agent_entitlement
from service.mcp_api_key import create_mcp_api_key, list_mcp_api_keys, revoke_mcp_api_key
from service.space_access import list_agent_space_ids, set_api_key_spaces

router = APIRouter(prefix="/mcp/api-keys", tags=["mcp-api-keys"])


def _require_mcp_enabled() -> None:
    if not settings.MCP_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MCP is not enabled on this server",
        )


@router.post("", response_model=McpApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    body: McpApiKeyCreate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> McpApiKeyCreated:
    """Create a user-managed MCP API key (plaintext shown once). Requires JWT."""
    _require_mcp_enabled()
    await require_agent_entitlement(db, current_user.id)
    try:
        row, plaintext = await create_mcp_api_key(
            db,
            user_id=current_user.id,
            name=body.name,
            scope=body.scope,
        )
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=e.detail) from e
    return McpApiKeyCreated(
        id=row.id,
        name=row.name,
        key_prefix=row.key_prefix,
        scopes=row.scopes,
        space_ids=await list_agent_space_ids(db, "mcp_api_key", row.id),
        api_key=plaintext,
        created_at=row.created_at,
    )


@router.get("", response_model=List[McpApiKeyRead])
async def list_api_keys(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> List[McpApiKeyRead]:
    """List MCP API keys for the current user (prefixes only). Requires JWT."""
    _require_mcp_enabled()
    rows = await list_mcp_api_keys(db, current_user.id)
    reads = []
    for row in rows:
        item = McpApiKeyRead.model_validate(row)
        item.space_ids = await list_agent_space_ids(db, "mcp_api_key", row.id)
        reads.append(item)
    return reads


@router.put("/{key_id}/spaces", response_model=McpSpaceIds)
async def put_api_key_spaces(
    key_id: int,
    body: McpSpaceIds,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> McpSpaceIds:
    _require_mcp_enabled()
    try:
        space_ids = await set_api_key_spaces(db, current_user.id, key_id, body.space_ids)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=e.detail) from e
    return McpSpaceIds(space_ids=space_ids)


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_api_key(
    key_id: int,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    """Revoke an MCP API key by id. Requires JWT."""
    _require_mcp_enabled()
    try:
        await revoke_mcp_api_key(db, user_id=current_user.id, key_id=key_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=e.detail) from e
    return None
