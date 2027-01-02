from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from exceptions import PaymentRequiredError
from service.access_code import get_active_access_grant
from service.billing import SUBSCRIPTION_STATUS_ACTIVE, get_subscription_for_user

AGENT_CONNECTIONS_DETAIL = "Agent connections need Flit Core"
APP_SYNC_DETAIL = "App sync needs Flit Core"


async def has_entitlement(db: AsyncSession, user_id: int) -> bool:
    """True when billing is off, or user has active subscription or access-code grant."""
    from service.billing import is_billing_configured

    if not is_billing_configured():
        return True
    sub = await get_subscription_for_user(db, user_id)
    if sub and sub.status == SUBSCRIPTION_STATUS_ACTIVE:
        return True
    grant = await get_active_access_grant(db, user_id)
    return grant is not None


# Existing name used by older call sites.
user_has_active_entitlement = has_entitlement


async def require_agent_entitlement(db: AsyncSession, user_id: int) -> None:
    """Raise PaymentRequiredError (402) when agent connections need a paid account."""
    if await has_entitlement(db, user_id):
        return
    raise PaymentRequiredError(AGENT_CONNECTIONS_DETAIL)


async def require_sync_entitlement(db: AsyncSession, user_id: int) -> None:
    """Raise PaymentRequiredError (402) when app sync needs a paid account."""
    if await has_entitlement(db, user_id):
        return
    raise PaymentRequiredError(APP_SYNC_DETAIL)


async def require_active_entitlement(db: AsyncSession, user_id: int) -> None:
    """Raise PaymentRequiredError (402) when billing is on and user lacks entitlement."""
    await require_agent_entitlement(db, user_id)
