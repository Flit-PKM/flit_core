"""Connected-app OAuth scope tiers on connect exchange."""

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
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
