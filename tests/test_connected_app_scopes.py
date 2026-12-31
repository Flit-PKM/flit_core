"""Connected-app OAuth scope tiers on connect exchange and sync."""

from unittest.mock import patch

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from models.connected_app import ConnectedApp
from models.user import User
from schemas.sync import NoteSync
from service.oauth import issue_tokens_for_connected_app
from service.user import create_user


def _exchange_payload(code: str, scope: str = "apply") -> dict:
    return {
        "connection_code": code,
        "app_slug": "flit",
        "device_name": "Mac",
        "platform": "macOS",
        "app_version": "1.0.0",
        "scope": scope,
    }


@pytest.mark.asyncio
async def test_exchange_rejects_read_write_scope(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    await create_user(test_db_session, user_data)
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": sample_user_data["password"]},
    )
    jwt = login.json()["access_token"]
    req = test_client.post(
        "/api/connect/request-code",
        json={},
        headers={"Authorization": f"Bearer {jwt}"},
    )
    code = req.json()["connection_code"]

    r = test_client.post(
        "/api/connect/exchange",
        json=_exchange_payload(code, scope="read write"),
    )
    assert r.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.asyncio
async def test_exchange_rejects_propose_scope(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    await create_user(test_db_session, user_data)
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": sample_user_data["password"]},
    )
    jwt = login.json()["access_token"]
    req = test_client.post(
        "/api/connect/request-code",
        json={},
        headers={"Authorization": f"Bearer {jwt}"},
    )
    code = req.json()["connection_code"]

    r = test_client.post(
        "/api/connect/exchange",
        json=_exchange_payload(code, scope="propose"),
    )
    assert r.status_code == status.HTTP_400_BAD_REQUEST
    assert "MCP" in r.json().get("detail", "")


@pytest.mark.asyncio
async def test_read_scope_cannot_sync_push(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user = User(
        username="scopeuser",
        email="scope@example.com",
        password_hash=get_password_hash("password123"),
        is_active=True,
        is_verified=False,
    )
    test_db_session.add(user)
    await test_db_session.flush()
    app = ConnectedApp(
        user_id=user.id,
        app_slug="flit",
        device_name="Device",
        platform="test",
        app_version="1.0",
    )
    test_db_session.add(app)
    await test_db_session.flush()
    access, _ = await issue_tokens_for_connected_app(
        test_db_session, app.id, user.id, scopes="read"
    )
    await test_db_session.commit()

    note = NoteSync(
        core_id=None,
        title="T",
        content="Body",
        type="BASE",
        version=1,
        is_deleted=False,
    )
    with patch("service.billing.is_billing_configured", return_value=False):
        r = test_client.post(
            "/api/sync/notes",
            json=note.model_dump(by_alias=True),
            headers={"Authorization": f"Bearer {access.token}"},
        )
    assert r.status_code == status.HTTP_403_FORBIDDEN
    assert "apply" in r.json().get("detail", "").lower()


@pytest.mark.asyncio
async def test_apply_scope_can_sync_push(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user = User(
        username="applyuser",
        email="apply@example.com",
        password_hash=get_password_hash("password123"),
        is_active=True,
        is_verified=False,
    )
    test_db_session.add(user)
    await test_db_session.flush()
    app = ConnectedApp(
        user_id=user.id,
        app_slug="flit",
        device_name="Device",
        platform="test",
        app_version="1.0",
    )
    test_db_session.add(app)
    await test_db_session.flush()
    access, _ = await issue_tokens_for_connected_app(
        test_db_session, app.id, user.id, scopes="apply"
    )
    await test_db_session.commit()

    note = NoteSync(
        core_id=None,
        title="T",
        content="Body",
        type="BASE",
        version=1,
        is_deleted=False,
    )
    with patch("service.billing.is_billing_configured", return_value=False):
        r = test_client.post(
            "/api/sync/notes",
            json=note.model_dump(by_alias=True),
            headers={"Authorization": f"Bearer {access.token}"},
        )
    assert r.status_code == 200