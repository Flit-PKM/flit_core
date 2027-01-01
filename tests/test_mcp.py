"""Tests for MCP server, OAuth metadata, API keys, and entitlement."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from config import settings
from main import app
from models.plan_subscription import PlanSubscription
from service.billing import SUBSCRIPTION_STATUS_ACTIVE
from service.entitlement import ENTITLEMENT_REQUIRED_DETAIL, MCP_ENTITLEMENT_JSONRPC_CODE
from service.mcp_api_key import create_mcp_api_key
from service.user import create_user
from auth.password import get_password_hash
from service.access_code import activate_code, create_access_code


def _mcp_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
    }


def _tools_list(test_client, token: str) -> dict:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {},
    }
    response = test_client.post("/mcp", headers=_mcp_headers(token), json=body)
    assert response.status_code == 200
    data = response.json()
    assert "result" in data
    return data


def _resources_read(test_client, token: str, uri: str) -> dict:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "resources/read",
        "params": {"uri": uri},
    }
    response = test_client.post("/mcp", headers=_mcp_headers(token), json=body)
    assert response.status_code == 200
    data = response.json()
    assert "result" in data, data
    return data


@pytest.mark.asyncio
async def test_oauth_protected_resource_metadata(mcp_enabled, test_client):
    response = test_client.get("/.well-known/oauth-protected-resource")
    assert response.status_code == 200
    data = response.json()
    assert data["resource"] == "http://testserver/mcp"
    assert set(data["scopes_supported"]) == {"read", "propose", "apply"}


@pytest.mark.asyncio
async def test_oauth_authorization_server_metadata(mcp_enabled, test_client):
    response = test_client.get("/.well-known/oauth-authorization-server")
    assert response.status_code == 200
    data = response.json()
    assert data["issuer"] == "http://testserver"
    assert data["authorization_endpoint"] == "http://testserver/mcp/oauth/authorize"


@pytest.mark.asyncio
async def test_get_mcp_unauthenticated_returns_401_not_spa(mcp_enabled, test_client):
    response = test_client.get("/mcp")
    assert response.status_code == 401
    content_type = response.headers.get("content-type", "")
    assert "text/html" not in content_type
    body = response.json()
    www = response.headers.get("www-authenticate", "").lower()
    assert "resource_metadata" in www or body.get("resource_metadata")
    assert body.get("error") == "Authentication required"


@pytest.mark.asyncio
async def test_mcp_tools_list_apply_scope_sees_vault_tools(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    await test_db_session.commit()
    _, plaintext = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="test", scope="apply"
    )
    await test_db_session.commit()
    data = _tools_list(test_client, plaintext)
    names = {t["name"] for t in data["result"]["tools"]}
    assert names == {
        "search",
        "read",
        "links",
        "suggest_edit",
        "review",
        "create_note",
        "append_note",
    }


@pytest.mark.asyncio
async def test_mcp_user_profile_resource(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    await test_db_session.commit()
    _, plaintext = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="profile", scope="read"
    )
    await test_db_session.commit()
    data = _resources_read(test_client, plaintext, "flit://user/profile")
    import json

    payload = json.loads(data["result"]["contents"][0]["text"])
    assert payload["email"] == user.email


@pytest.mark.asyncio
async def test_mcp_api_keys_crud(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    await create_user(test_db_session, user_data)
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": "testpassword123"},
    )
    assert login.status_code == 200
    jwt = login.json()["access_token"]

    create_resp = test_client.post(
        "/mcp/api-keys",
        headers={"Authorization": f"Bearer {jwt}"},
        json={"name": "ci", "scope": "read"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["api_key"].startswith("flit_mcp_")

    list_resp = test_client.get(
        "/mcp/api-keys",
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert list_resp.status_code == 200
    assert len(list_resp.json()) >= 1

    delete_resp = test_client.delete(
        f"/mcp/api-keys/{created['id']}",
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert delete_resp.status_code == 204


@pytest.mark.asyncio
async def test_oauth_pkce_token_exchange(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    await test_db_session.commit()

    import base64
    import hashlib
    import secrets

    from service.mcp_oauth import (
        create_pending_authorization,
        issue_authorization_code,
        set_pending_user,
    )

    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    pending = await create_pending_authorization(
        test_db_session,
        state="state123",
        client_id="mcp-dev",
        redirect_uri="http://127.0.0.1:8080/oauth/callback",
        resource="http://testserver/mcp",
        scope="read",
        code_challenge=challenge,
        code_challenge_method="S256",
    )
    await set_pending_user(test_db_session, pending, user.id)
    code = await issue_authorization_code(test_db_session, pending)
    await test_db_session.commit()

    token_resp = test_client.post(
        "/mcp/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://127.0.0.1:8080/oauth/callback",
            "client_id": "mcp-dev",
            "code_verifier": verifier,
            "resource": "http://testserver/mcp",
        },
    )
    assert token_resp.status_code == 200
    body = token_resp.json()
    assert "access_token" in body
    assert body["scope"] == "read"


@pytest.mark.asyncio
async def test_oauth_token_authenticates_mcp_post(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    await test_db_session.commit()

    import base64
    import hashlib
    import secrets

    from service.mcp_oauth import (
        create_pending_authorization,
        issue_authorization_code,
        set_pending_user,
    )

    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    pending = await create_pending_authorization(
        test_db_session,
        state="mcp-post-state",
        client_id="mcp-dev",
        redirect_uri="http://127.0.0.1:8080/oauth/callback",
        resource="http://testserver/mcp",
        scope="read",
        code_challenge=challenge,
        code_challenge_method="S256",
    )
    await set_pending_user(test_db_session, pending, user.id)
    code = await issue_authorization_code(test_db_session, pending)
    await test_db_session.commit()

    token_resp = test_client.post(
        "/mcp/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "http://127.0.0.1:8080/oauth/callback",
            "client_id": "mcp-dev",
            "code_verifier": verifier,
            "resource": "http://testserver/mcp",
        },
    )
    assert token_resp.status_code == 200
    access_token = token_resp.json()["access_token"]

    init_resp = test_client.post(
        "/mcp",
        headers=_mcp_headers(access_token),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "Flit Core MCP"
    assert "instructions" in init_resp.json()["result"]

    tools_resp = test_client.post(
        "/mcp",
        headers=_mcp_headers(access_token),
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert tools_resp.status_code == 200
    names = {t["name"] for t in tools_resp.json()["result"]["tools"]}
    assert names == {"search", "read", "links", "review"}


def test_openapi_includes_mcp_catalog_by_default(test_client):
    app.openapi_schema = None
    response = test_client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert "/mcp/catalog" in schema["paths"]
    assert "McpJsonRpcRequest" in schema.get("components", {}).get("schemas", {})
    assert {t["name"] for t in schema.get("x-mcp-tools", [])} >= {"search", "read"}


@pytest.mark.asyncio
async def test_openapi_includes_mcp_protocol_when_enabled(mcp_enabled, test_client):
    app.openapi_schema = None
    response = test_client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert "/mcp" in schema["paths"]
    assert "post" in schema["paths"]["/mcp"]
    assert "/mcp/oauth/token" in schema["paths"]


@pytest.mark.asyncio
async def test_mcp_catalog_endpoint(test_client, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "http://testserver")
    response = test_client.get("/mcp/catalog")
    assert response.status_code == 200
    data = response.json()
    assert {t["name"] for t in data["tools"]} >= {"search", "read", "suggest_edit"}
    assert data["server"]["name"] == "Flit Core MCP"
    assert data["server"]["base_url"] == "http://testserver/mcp"
    assert data["resources"]
    assert any(r["uri_template"] == "flit://user/profile" for r in data["resources"])


@pytest.mark.asyncio
async def test_mcp_docs_endpoint(test_client):
    response = test_client.get("/mcp/docs")
    assert response.status_code == 200
    assert "text/markdown" in response.headers.get("content-type", "")
    assert "Flit MCP Integration Guide" in response.text


@pytest.mark.asyncio
async def test_mcp_tools_list_blocked_without_entitlement_when_billing_on(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="blocked", scope="read"
    )
    await test_db_session.commit()

    with patch("service.billing.is_billing_configured", return_value=True):
        response = test_client.post(
            "/mcp",
            headers=_mcp_headers(api_key),
            json={"jsonrpc": "2.0", "id": 99, "method": "tools/list", "params": {}},
        )
    assert response.status_code == 200
    data = response.json()
    assert data["error"]["code"] == MCP_ENTITLEMENT_JSONRPC_CODE
    assert ENTITLEMENT_REQUIRED_DETAIL in data["error"]["message"]


@pytest.mark.asyncio
async def test_mcp_tools_list_allowed_with_active_subscription_when_billing_on(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    test_db_session.add(
        PlanSubscription(
            user_id=user.id,
            dodo_subscription_id="sub_mcp_test",
            dodo_customer_id="cus_mcp",
            status=SUBSCRIPTION_STATUS_ACTIVE,
            product_id="prod_mcp",
            current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
        )
    )
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="subscribed", scope="read"
    )
    await test_db_session.commit()

    with patch("service.billing.is_billing_configured", return_value=True):
        data = _tools_list(test_client, api_key)
    assert "tools" in data["result"]


@pytest.mark.asyncio
async def test_mcp_tools_list_allowed_with_access_grant_when_billing_on(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    admin = await create_user(
        test_db_session,
        {
            "username": "admin_mcp",
            "email": "admin_mcp@example.com",
            "password_hash": get_password_hash("adminpass123"),
            "is_verified": False,
        },
    )
    access_code = await create_access_code(
        db=test_db_session, period_weeks=4, created_by=admin.id
    )
    await activate_code(db=test_db_session, code=access_code.code, user_id=user.id)
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="grant", scope="read"
    )
    await test_db_session.commit()

    with patch("service.billing.is_billing_configured", return_value=True):
        data = _tools_list(test_client, api_key)
    assert "tools" in data["result"]


@pytest.mark.asyncio
async def test_mcp_api_key_create_allowed_without_entitlement_when_billing_on(
    mcp_enabled, test_client, test_db_session, sample_user_data
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    await create_user(test_db_session, user_data)
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": "testpassword123"},
    )
    jwt = login.json()["access_token"]

    with patch("service.billing.is_billing_configured", return_value=True):
        create_resp = test_client.post(
            "/mcp/api-keys",
            headers={"Authorization": f"Bearer {jwt}"},
            json={"name": "no-entitlement", "scope": "read"},
        )
    assert create_resp.status_code == 201
