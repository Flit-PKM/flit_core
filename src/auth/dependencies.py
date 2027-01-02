from typing import Literal, NamedTuple

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import jwt as jose_jwt
from sqlalchemy.ext.asyncio import AsyncSession

from auth.jwt import decode_login_token_claims
from database.session import get_async_session
from flit_mcp.scopes import APPLY_SCOPE, READ_SCOPE, tier_includes
from models.user import User
from service.entitlement import require_sync_entitlement
from service.oauth import validate_access_token
from service.revoked_jwt import is_jti_revoked
from service.user import get_user_by_email

security = HTTPBearer()


class OAuthContext(NamedTuple):
    """OAuth token context for sync endpoints."""

    user_id: int
    connected_app_id: int
    scopes_raw: str


class ApiBearerContext(NamedTuple):
    """Login JWT (full access) or connected-app OAuth with a tier."""

    user_id: int
    auth_kind: Literal["login", "connected_app"]
    scopes_raw: str | None


def bearer_allows_tier(ctx: ApiBearerContext, required: str) -> bool:
    if ctx.auth_kind == "login":
        return True
    return tier_includes(ctx.scopes_raw or READ_SCOPE, required)


async def get_sync_oauth_context(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_session),
) -> OAuthContext:
    """Connected-app OAuth token for sync routes."""
    token = credentials.credentials
    result = await validate_access_token(db, token)
    if not result:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    connected_app_id, user_id, scopes_raw = result
    await require_sync_entitlement(db, user_id)
    return OAuthContext(
        user_id=user_id, connected_app_id=connected_app_id, scopes_raw=scopes_raw
    )


async def require_sync_apply(
    oauth_ctx: OAuthContext = Depends(get_sync_oauth_context),
) -> OAuthContext:
    if not tier_includes(oauth_ctx.scopes_raw, APPLY_SCOPE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="apply scope required",
        )
    return oauth_ctx


async def get_api_bearer_context(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_session),
) -> ApiBearerContext:
    """Login JWT or connected-app OAuth (for routes that accept both)."""
    token = credentials.credentials
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_login_token_claims(token)
    if payload is not None:
        raw_claims = jose_jwt.get_unverified_claims(token)
        jti = raw_claims.get("jti") or payload.get("jti")
        if jti and not await is_jti_revoked(db, str(jti)):
            username = payload.get("sub")
            if isinstance(username, str):
                user = await get_user_by_email(db, username)
                if user is not None and user.is_active:
                    return ApiBearerContext(
                        user_id=user.id, auth_kind="login", scopes_raw=None
                    )

    oauth_result = await validate_access_token(db, token)
    if oauth_result:
        _app_id, user_id, scopes_raw = oauth_result
        await require_sync_entitlement(db, user_id)
        return ApiBearerContext(
            user_id=user_id, auth_kind="connected_app", scopes_raw=scopes_raw
        )

    raise credentials_exception


async def require_line_edits_read(
    ctx: ApiBearerContext = Depends(get_api_bearer_context),
) -> ApiBearerContext:
    if not bearer_allows_tier(ctx, READ_SCOPE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="read scope required",
        )
    return ctx




async def require_active_subscription_for_sync(
    oauth_ctx: OAuthContext = Depends(get_sync_oauth_context),
    db: AsyncSession = Depends(get_async_session),
) -> None:
    """Require entitlement for sync routes. Raises 402 when billing is configured and user lacks it."""
    await require_sync_entitlement(db, oauth_ctx.user_id)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_async_session),
) -> User:
    """Get the current authenticated user from JWT token.

    Login JWTs use email in ``sub``; OAuth/MCP tokens use user_id — do not reuse
    this dependency for those token types.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    token = credentials.credentials
    payload = decode_login_token_claims(token)
    if payload is None:
        raise credentials_exception

    # jti may not appear on all jwt.decode code paths; unverified claims are safe after verify above.
    raw_claims = jose_jwt.get_unverified_claims(token)
    jti = raw_claims.get("jti") or payload.get("jti")
    if not jti:
        raise credentials_exception
    revoked = await is_jti_revoked(db, str(jti))
    if revoked:
        raise credentials_exception

    username = payload.get("sub")
    if username is None or not isinstance(username, str):
        raise credentials_exception

    # Get user by email (username in JWT is email)
    user = await get_user_by_email(db, username)
    if user is None:
        raise credentials_exception

    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Get the current active user."""
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user",
        )
    return current_user


async def get_current_superuser(
    current_user: User = Depends(get_current_active_user),
) -> User:
    """Get the current superuser. Raises 403 if user is not a superuser."""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized. Superuser access required.",
        )
    return current_user
