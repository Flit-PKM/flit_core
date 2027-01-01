"""Per-agent space grants."""

from __future__ import annotations

import json

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from service.mcp_api_key import create_mcp_api_key
from service.space_files import create_space, put_file
from service.user import create_user


def _login(test_client, email: str) -> str:
    response = test_client.post(
        "/api/auth/login-json", json={"email": email, "password": "testpassword123"}
    )
    assert response.status_code == status.HTTP_200_OK
    return response.json()["access_token"]


def _mcp_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
    }


def _tools_call(test_client, token: str, name: str, arguments: dict | None = None) -> dict:
    response = test_client.post(
        "/mcp",
        headers=_mcp_headers(token),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )
    assert response.status_code == 200
    return response.json()


def _tool_error(data: dict) -> bool:
    if "error" in data:
        return True
    text = json.dumps(data).lower()
    return "not found" in text or "no space access" in text


@pytest.mark.asyncio
async def test_new_key_defaults_to_oldest_space_and_hides_others(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await create_user(
        test_db_session,
        {
            "username": "access",
            "email": "access@example.com",
            "password_hash": get_password_hash("testpassword123"),
            "is_active": True,
            "is_verified": True,
        },
    )
    older = await create_space(test_db_session, user.id, "Older")
    newer = await create_space(test_db_session, user.id, "Newer")
    hidden = await put_file(test_db_session, newer.id, "Secret.md", b"hidden note\n")
    visible = await put_file(test_db_session, older.id, "Open.md", b"visible note\n")
    key_row, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="agent", scope="apply"
    )
    await test_db_session.commit()

    jwt = _login(test_client, user.email)
    listed = test_client.get("/mcp/api-keys", headers={"Authorization": f"Bearer {jwt}"})
    assert listed.status_code == 200
    assert listed.json()[0]["space_ids"] == [older.id]

    init = test_client.post(
        "/mcp",
        headers=_mcp_headers(api_key),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        },
    ).json()
    instructions = init["result"]["instructions"]
    assert older.id in instructions
    assert newer.id not in instructions

    found = json.loads(
        _tools_call(test_client, api_key, "search", {"query": "note"})["result"]["content"][0]["text"]
    )
    assert {hit["file_id"] for hit in found} == {visible.id}

    blocked = _tools_call(test_client, api_key, "read", {"file_id": hidden.id})
    assert _tool_error(blocked)

    created = json.loads(
        _tools_call(
            test_client,
            api_key,
            "create_note",
            {"path": "New.md", "content": "ok\n"},
        )["result"]["content"][0]["text"]
    )
    assert created["space_id"] == older.id

    granted = test_client.put(
        f"/mcp/api-keys/{key_row.id}/spaces",
        headers={"Authorization": f"Bearer {jwt}"},
        json={"space_ids": [newer.id]},
    )
    assert granted.status_code == 200
    assert granted.json()["space_ids"] == [newer.id]

    moved = json.loads(
        _tools_call(
            test_client,
            api_key,
            "create_note",
            {"path": "Later.md", "content": "later\n"},
        )["result"]["content"][0]["text"]
    )
    assert moved["space_id"] == newer.id

    deleted = test_client.delete(
        f"/api/v1/spaces/{newer.id}",
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert deleted.status_code == 204
    after = test_client.get("/mcp/api-keys", headers={"Authorization": f"Bearer {jwt}"})
    assert after.json()[0]["space_ids"] == []
    denied = _tools_call(
        test_client, api_key, "create_note", {"path": "Nope.md", "content": "x\n"}
    )
    assert _tool_error(denied)
