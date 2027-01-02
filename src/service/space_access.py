"""Per-agent space grants for MCP API keys and OAuth connections."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import AuthorizationError, NotFoundError
from models.mcp_api_key import McpApiKey
from models.mcp_refresh_token import McpRefreshToken
from models.mcp_space_grant import McpSpaceGrant
from models.space import Space
from service.space_files import default_space, get_owned_space, list_spaces


async def grant_default_space(
    session: AsyncSession, user_id: int, auth_method: str, credential_id: int
) -> None:
    space = await default_space(session, user_id)
    await set_agent_spaces(session, user_id, auth_method, credential_id, [space.id])


async def copy_agent_spaces(
    session: AsyncSession,
    user_id: int,
    auth_method: str,
    old_credential_id: int,
    new_credential_id: int,
) -> None:
    ids = await list_agent_space_ids(session, auth_method, old_credential_id)
    await set_agent_spaces(session, user_id, auth_method, new_credential_id, ids)
    await session.execute(
        delete(McpSpaceGrant).where(
            McpSpaceGrant.auth_method == auth_method,
            McpSpaceGrant.credential_id == old_credential_id,
        )
    )


async def list_agent_space_ids(
    session: AsyncSession, auth_method: str, credential_id: int | None
) -> list[str]:
    if credential_id is None:
        return []
    result = await session.execute(
        select(McpSpaceGrant.space_id).where(
            McpSpaceGrant.auth_method == auth_method,
            McpSpaceGrant.credential_id == credential_id,
        )
    )
    return [row[0] for row in result.all()]


async def list_allowed_spaces(session: AsyncSession, ctx) -> list[Space]:
    allowed = set(await list_agent_space_ids(session, ctx.auth_method, _credential_int(ctx)))
    return [space for space in await list_spaces(session, ctx.user_id) if space.id in allowed]


async def require_agent_space(session: AsyncSession, ctx, space_id: str) -> None:
    allowed = await list_agent_space_ids(session, ctx.auth_method, _credential_int(ctx))
    if space_id not in allowed:
        raise NotFoundError("space not found")


async def default_allowed_space(session: AsyncSession, ctx) -> Space:
    allowed = await list_allowed_spaces(session, ctx)
    if not allowed:
        raise AuthorizationError("no space access")
    default = await default_space(session, ctx.user_id)
    for space in allowed:
        if space.id == default.id:
            return space
    return allowed[0]


async def set_agent_spaces(
    session: AsyncSession,
    user_id: int,
    auth_method: str,
    credential_id: int,
    space_ids: list[str],
) -> list[str]:
    cleaned: list[str] = []
    for space_id in space_ids:
        await get_owned_space(session, space_id, user_id)
        if space_id not in cleaned:
            cleaned.append(space_id)
    await session.execute(
        delete(McpSpaceGrant).where(
            McpSpaceGrant.auth_method == auth_method,
            McpSpaceGrant.credential_id == credential_id,
        )
    )
    for space_id in cleaned:
        session.add(
            McpSpaceGrant(
                user_id=user_id,
                auth_method=auth_method,
                credential_id=credential_id,
                space_id=space_id,
            )
        )
    await session.flush()
    return cleaned


async def set_api_key_spaces(
    session: AsyncSession, user_id: int, key_id: int, space_ids: list[str]
) -> list[str]:
    row = await session.get(McpApiKey, key_id)
    if row is None or row.user_id != user_id or row.revoked_at is not None:
        raise NotFoundError("API key not found")
    return await set_agent_spaces(session, user_id, "mcp_api_key", key_id, space_ids)


async def set_connection_spaces(
    session: AsyncSession, user_id: int, connection_id: int, space_ids: list[str]
) -> list[str]:
    row = await session.get(McpRefreshToken, connection_id)
    if row is None or row.user_id != user_id or row.revoked_at is not None:
        raise NotFoundError("Connection not found")
    return await set_agent_spaces(session, user_id, "mcp_oauth", connection_id, space_ids)


def _credential_int(ctx) -> int | None:
    if not ctx.credential_id or not str(ctx.credential_id).isdigit():
        return None
    return int(ctx.credential_id)
