"""Paid vs free gates for agent connections and app sync."""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import status

from auth.password import get_password_hash
from models.plan_subscription import PlanSubscription
from service.access_code import activate_code, create_access_code
from service.billing import SUBSCRIPTION_STATUS_ACTIVE
from service.entitlement import (
    AGENT_CONNECTIONS_DETAIL,
    APP_SYNC_DETAIL,
    has_entitlement,
)
from service.mcp_api_key import create_mcp_api_key
from service.mcp_oauth import (
    create_pending_authorization,
    issue_authorization_code,
    set_pending_user,
)
from service.user import create_user
from test_mcp import _mcp_headers
from test_mcp_connections import _oauth_tokens_via_pkce


def _login(test_client, email: str, password: str) -> str:
    response = test_client.post(
        "/api/auth/login-json",
        json={"email": email, "password": password},
    )
    assert response.status_code == status.HTTP_200_OK
    return response.json()["access_token"]


async def _make_user(test_db_session, sample_user_data, *, email: str | None = None):
    user_data = sample_user_data.copy()
    if email:
        user_data["email"] = email
        user_data["username"] = email.split("@")[0]
    password = user_data.pop("password")
    user_data["password_hash"] = get_password_hash(password)
    user = await create_user(test_db_session, user_data)
    await test_db_session.commit()
    return user, password


async def _add_subscription(test_db_session, user_id: int, suffix: str) -> PlanSubscription:
    sub = PlanSubscription(
        user_id=user_id,
        dodo_subscription_id=f"sub_{suffix}",
        dodo_customer_id=f"cus_{suffix}",
        status=SUBSCRIPTION_STATUS_ACTIVE,
        product_id=f"prod_{suffix}",
        current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
    )
    test_db_session.add(sub)
    await test_db_session.commit()
    return sub


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


@pytest.mark.asyncio
async def test_has_entitlement_free_paid_and_grant(test_db_session, sample_user_data):
    user, _ = await _make_user(test_db_session, sample_user_data)
    with patch("service.billing.is_billing_configured", return_value=True):
        assert await has_entitlement(test_db_session, user.id) is False

    await _add_subscription(test_db_session, user.id, "helper")
    with patch("service.billing.is_billing_configured", return_value=True):
        assert await has_entitlement(test_db_session, user.id) is True

    grant_user, _ = await _make_user(
        test_db_session, sample_user_data, email="grant@example.com"
    )
    admin, _ = await _make_user(
        test_db_session, sample_user_data, email="admin-paid@example.com"
    )
    code = await create_access_code(
        db=test_db_session, period_weeks=2, created_by=admin.id
    )
    await activate_code(db=test_db_session, code=code.code, user_id=grant_user.id)
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        assert await has_entitlement(test_db_session, grant_user.id) is True


@pytest.mark.asyncio
async def test_web_spaces_remain_free_when_billing_on(
    test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    token = _login(test_client, user.email, password)
    with patch("service.billing.is_billing_configured", return_value=True):
        spaces = test_client.get(
            "/api/v1/spaces", headers={"Authorization": f"Bearer {token}"}
        )
        profile = test_client.get(
            "/api/user/", headers={"Authorization": f"Bearer {token}"}
        )
        apps = test_client.get(
            "/api/connected-apps", headers={"Authorization": f"Bearer {token}"}
        )
    assert spaces.status_code == 200
    assert profile.status_code == 200
    assert apps.status_code == 200


@pytest.mark.asyncio
async def test_mcp_api_key_create_free_vs_paid(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    token = _login(test_client, user.email, password)
    headers = {"Authorization": f"Bearer {token}"}

    with patch("service.billing.is_billing_configured", return_value=True):
        blocked = test_client.post(
            "/mcp/api-keys", headers=headers, json={"name": "free", "scope": "read"}
        )
        listed = test_client.get("/mcp/api-keys", headers=headers)
    assert blocked.status_code == 402
    assert blocked.json()["detail"] == AGENT_CONNECTIONS_DETAIL
    assert listed.status_code == 200

    await _add_subscription(test_db_session, user.id, "keys")
    with patch("service.billing.is_billing_configured", return_value=True):
        created = test_client.post(
            "/mcp/api-keys", headers=headers, json={"name": "paid", "scope": "read"}
        )
    assert created.status_code == 201
    assert created.json()["api_key"].startswith("flit_mcp_")


@pytest.mark.asyncio
async def test_mcp_request_stops_when_subscription_lapses_without_deleting_key(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    sub = await _add_subscription(test_db_session, user.id, "lapse")
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="lapse", scope="read"
    )
    await test_db_session.commit()

    with patch("service.billing.is_billing_configured", return_value=True):
        ok = test_client.post(
            "/mcp",
            headers=_mcp_headers(api_key),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
    assert ok.status_code == 200

    sub.status = "cancelled"
    await test_db_session.commit()
    jwt = _login(test_client, user.email, password)
    with patch("service.billing.is_billing_configured", return_value=True):
        blocked = test_client.post(
            "/mcp",
            headers=_mcp_headers(api_key),
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        listed = test_client.get(
            "/mcp/api-keys", headers={"Authorization": f"Bearer {jwt}"}
        )
    assert blocked.status_code == 402
    assert blocked.json()["detail"] == AGENT_CONNECTIONS_DETAIL
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    sub.status = SUBSCRIPTION_STATUS_ACTIVE
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        restored = test_client.post(
            "/mcp",
            headers=_mcp_headers(api_key),
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        )
    assert restored.status_code == 200


@pytest.mark.asyncio
async def test_mcp_oauth_token_free_vs_paid(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    user_id = user.id
    email = user.email
    verifier, challenge = _pkce_pair()
    pending = await create_pending_authorization(
        test_db_session,
        state="paid-oauth-state",
        client_id="mcp-dev",
        redirect_uri="http://127.0.0.1:8080/oauth/callback",
        resource="http://testserver/mcp",
        scope="read",
        code_challenge=challenge,
        code_challenge_method="S256",
    )
    await set_pending_user(test_db_session, pending, user_id)
    code = await issue_authorization_code(test_db_session, pending)
    await test_db_session.commit()

    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": "http://127.0.0.1:8080/oauth/callback",
        "client_id": "mcp-dev",
        "code_verifier": verifier,
        "resource": "http://testserver/mcp",
    }
    with patch("service.billing.is_billing_configured", return_value=True):
        blocked = test_client.post("/mcp/oauth/token", data=payload)
    assert blocked.status_code == 402
    assert blocked.json()["detail"] == AGENT_CONNECTIONS_DETAIL

    await _add_subscription(test_db_session, user_id, "oauth")
    with patch("service.billing.is_billing_configured", return_value=True):
        allowed = test_client.post("/mcp/oauth/token", data=payload)
    assert allowed.status_code == 200
    refresh = allowed.json()["refresh_token"]

    from sqlalchemy import select
    from models.plan_subscription import PlanSubscription as Sub

    row = (
        await test_db_session.execute(select(Sub).where(Sub.user_id == user_id))
    ).scalar_one()
    row.status = "expired"
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        refresh_blocked = test_client.post(
            "/mcp/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "resource": "http://testserver/mcp",
            },
        )
        listed = test_client.get(
            "/mcp/connections",
            headers={"Authorization": f"Bearer {_login(test_client, email, password)}"},
        )
    assert refresh_blocked.status_code == 402
    assert refresh_blocked.json()["detail"] == AGENT_CONNECTIONS_DETAIL
    assert listed.status_code == 200
    assert len(listed.json()) == 1


@pytest.mark.asyncio
async def test_mcp_oauth_refresh_works_again_after_resubscribe(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user, _ = await _make_user(test_db_session, sample_user_data)
    sub = await _add_subscription(test_db_session, user.id, "reoauth")
    tokens = await _oauth_tokens_via_pkce(test_db_session, test_client, user.id)
    sub.status = "cancelled"
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        blocked = test_client.post(
            "/mcp",
            headers=_mcp_headers(tokens["access_token"]),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
    assert blocked.status_code == 402

    sub.status = SUBSCRIPTION_STATUS_ACTIVE
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        restored = test_client.post(
            "/mcp",
            headers=_mcp_headers(tokens["access_token"]),
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
    assert restored.status_code == 200


@pytest.mark.asyncio
async def test_connect_and_refresh_free_vs_paid(
    test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    user_id = user.id
    email = user.email
    token = _login(test_client, email, password)
    headers = {"Authorization": f"Bearer {token}"}

    with patch("service.billing.is_billing_configured", return_value=True):
        blocked_code = test_client.post(
            "/api/connect/request-code", json={}, headers=headers
        )
    assert blocked_code.status_code == 402
    assert blocked_code.json()["detail"] == APP_SYNC_DETAIL

    await _add_subscription(test_db_session, user_id, "sync")
    with patch("service.billing.is_billing_configured", return_value=True):
        req = test_client.post("/api/connect/request-code", json={}, headers=headers)
    assert req.status_code == 200
    code = req.json()["connection_code"]

    exchange_body = {
        "connection_code": code,
        "app_slug": "flit",
        "device_name": "Pixel",
        "platform": "android",
        "app_version": "1.0.0",
        "scope": "apply",
    }
    with patch("service.billing.is_billing_configured", return_value=True):
        exchanged = test_client.post("/api/connect/exchange", json=exchange_body)
    assert exchanged.status_code == 200
    refresh = exchanged.json()["refresh_token"]

    from sqlalchemy import select

    row = (
        await test_db_session.execute(
            select(PlanSubscription).where(PlanSubscription.user_id == user_id)
        )
    ).scalar_one()
    row.status = "cancelled"
    await test_db_session.commit()

    with patch("service.billing.is_billing_configured", return_value=True):
        refresh_blocked = test_client.post(
            "/api/oauth/token",
            json={"grant_type": "refresh_token", "refresh_token": refresh},
        )
        listed = test_client.get("/api/connected-apps", headers=headers)
        new_code = test_client.post(
            "/api/connect/request-code", json={}, headers=headers
        )
    assert refresh_blocked.status_code == 402
    assert refresh_blocked.json()["detail"] == APP_SYNC_DETAIL
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert new_code.status_code == 402

    row.status = SUBSCRIPTION_STATUS_ACTIVE
    await test_db_session.commit()
    with patch("service.billing.is_billing_configured", return_value=True):
        refresh_ok = test_client.post(
            "/api/oauth/token",
            json={"grant_type": "refresh_token", "refresh_token": refresh},
        )
    assert refresh_ok.status_code == 200


@pytest.mark.asyncio
async def test_connect_exchange_blocked_for_free_user_when_billing_on(
    test_client, test_db_session, sample_user_data
):
    user, password = await _make_user(test_db_session, sample_user_data)
    token = _login(test_client, user.email, password)
    req = test_client.post(
        "/api/connect/request-code",
        json={},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert req.status_code == 200
    code = req.json()["connection_code"]

    with patch("service.billing.is_billing_configured", return_value=True):
        blocked = test_client.post(
            "/api/connect/exchange",
            json={
                "connection_code": code,
                "app_slug": "flit",
                "device_name": "Pixel",
                "platform": "android",
                "app_version": "1.0.0",
                "scope": "read",
            },
        )
        listed = test_client.get(
            "/api/connected-apps",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert blocked.status_code == 402
    assert blocked.json()["detail"] == APP_SYNC_DETAIL
    assert listed.status_code == 200
    assert listed.json() == []
