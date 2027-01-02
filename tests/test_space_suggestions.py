"""Suggestion lifecycle and MCP space tool scopes."""

from __future__ import annotations

import json

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from service.mcp_api_key import create_mcp_api_key
from service.user import create_user
from service.space_files import create_space, get_file, put_file
from service.space_parse import decode_note_bytes
from service.space_suggestions import (
    accept_suggestion,
    add_relationship,
    list_suggestions,
    propose_suggestion,
)


def _login(test_client, email: str, password: str) -> str:
    r = test_client.post("/api/auth/login-json", json={"email": email, "password": password})
    assert r.status_code == status.HTTP_200_OK
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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


def _tool_json(data: dict):
    assert "result" in data, data
    return json.loads(data["result"]["content"][0]["text"])


async def _owner(session: AsyncSession, email: str):
    user = await create_user(
        session,
        {
            "username": email.split("@")[0],
            "email": email,
            "password_hash": get_password_hash("testpassword123"),
            "is_active": True,
            "is_verified": True,
        },
    )
    await session.commit()
    return user


@pytest.mark.asyncio
async def test_suggestion_accept_reject_stale_and_rest(
    test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "suggest@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"alpha\nbeta\n")
    pending = await propose_suggestion(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=1,
        expected="beta",
        new_text="gamma",
        created_by="test",
    )
    await test_db_session.commit()
    tok = _login(test_client, user.email, "testpassword123")

    listed = test_client.get(
        f"/api/v1/files/{row.id}/suggestions",
        headers=_auth(tok),
    )
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == pending.id

    accepted = test_client.post(
        f"/api/v1/suggestions/{pending.id}/accept",
        headers=_auth(tok),
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    body = test_client.get(
        f"/api/v1/files/{row.id}", headers=_auth(tok)
    ).json()["content"]
    assert "gamma" in body

    reject_row = await propose_suggestion(
        test_db_session,
        space.id,
        row.id,
        op="delete",
        line=0,
        expected="alpha",
        new_text=None,
        created_by="test",
    )
    await test_db_session.commit()
    rejected = test_client.post(
        f"/api/v1/suggestions/{reject_row.id}/reject",
        headers=_auth(tok),
    )
    assert rejected.json()["status"] == "rejected"

    stale = await propose_suggestion(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=0,
        expected="alpha",
        new_text="omega",
        created_by="test",
    )
    await test_db_session.commit()
    test_client.put(
        f"/api/v1/files/{row.id}",
        content=b"changed\ngamma\n",
        headers=_auth(tok),
    )
    listed = test_client.get(
        f"/api/v1/files/{row.id}/suggestions", headers=_auth(tok)
    )
    assert listed.json() == []
    gone = test_client.post(
        f"/api/v1/suggestions/{stale.id}/accept",
        headers=_auth(tok),
    )
    assert gone.status_code == 404


async def _pending(session, space_id, file_id, **kwargs):
    return await propose_suggestion(
        session, space_id, file_id, created_by="test", **kwargs
    )


@pytest.mark.asyncio
async def test_accept_insert_shifts_later_pending(test_db_session: AsyncSession):
    user = await _owner(test_db_session, "shift-insert@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"alpha\nbeta\ngamma\n")
    insert = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="insert_after",
        line=0,
        expected="alpha",
        new_text="inserted",
    )
    later = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=2,
        expected="gamma",
        new_text="GAMMA",
    )
    earlier = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=0,
        expected="alpha",
        new_text="ALPHA",
    )
    result = await accept_suggestion(test_db_session, space.id, insert.id)
    assert result["status"] == "accepted"
    kept = {s.id: s for s in await list_suggestions(test_db_session, space.id, row.id)}
    assert kept[later.id].line == 3
    assert kept[later.id].base_sha256 == result["content_sha256"]
    assert kept[earlier.id].line == 0
    accepted = await accept_suggestion(test_db_session, space.id, later.id)
    assert accepted["status"] == "accepted"


@pytest.mark.asyncio
async def test_accept_delete_shifts_later_and_drops_same_line(test_db_session: AsyncSession):
    user = await _owner(test_db_session, "shift-delete@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"alpha\nbeta\ngamma\n")
    delete = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="delete",
        line=1,
        expected="beta",
        new_text=None,
    )
    same = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=1,
        expected="beta",
        new_text="BETA",
    )
    later = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=2,
        expected="gamma",
        new_text="GAMMA",
    )
    earlier = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=0,
        expected="alpha",
        new_text="ALPHA",
    )
    result = await accept_suggestion(test_db_session, space.id, delete.id)
    assert result["status"] == "accepted"
    kept = {s.id: s for s in await list_suggestions(test_db_session, space.id, row.id)}
    assert same.id not in kept
    assert kept[later.id].line == 1
    assert kept[earlier.id].line == 0
    assert (await accept_suggestion(test_db_session, space.id, later.id))["status"] == "accepted"
    assert (await accept_suggestion(test_db_session, space.id, earlier.id))["status"] == "accepted"


@pytest.mark.asyncio
async def test_chain_of_accepts_keeps_pending_aligned(test_db_session: AsyncSession):
    user = await _owner(test_db_session, "shift-chain@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"a\nb\nc\nd\n")
    first = await _pending(
        test_db_session, space.id, row.id, op="replace", line=0, expected="a", new_text="A"
    )
    insert = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="insert_after",
        line=1,
        expected="b",
        new_text="X",
    )
    delete = await _pending(
        test_db_session, space.id, row.id, op="delete", line=2, expected="c", new_text=None
    )
    last = await _pending(
        test_db_session, space.id, row.id, op="replace", line=3, expected="d", new_text="D"
    )
    assert (await accept_suggestion(test_db_session, space.id, insert.id))["status"] == "accepted"
    kept = {s.id: s for s in await list_suggestions(test_db_session, space.id, row.id)}
    assert kept[first.id].line == 0
    assert kept[delete.id].line == 3
    assert kept[last.id].line == 4
    assert (await accept_suggestion(test_db_session, space.id, delete.id))["status"] == "accepted"
    kept = {s.id: s for s in await list_suggestions(test_db_session, space.id, row.id)}
    assert kept[first.id].line == 0
    assert kept[last.id].line == 3
    assert (await accept_suggestion(test_db_session, space.id, first.id))["status"] == "accepted"
    assert (await accept_suggestion(test_db_session, space.id, last.id))["status"] == "accepted"
    text = decode_note_bytes((await get_file(test_db_session, space.id, row.id)).raw_bytes)
    assert text.replace("\r\n", "\n") == "A\nb\nX\nD\n"


@pytest.mark.asyncio
async def test_mcp_apply_shifts_later_pending(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "shift-mcp@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"one\ntwo\nthree\n")
    later = await _pending(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=2,
        expected="three",
        new_text="THREE",
    )
    await test_db_session.commit()
    _, apply_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="apply", scope="apply"
    )
    await test_db_session.commit()
    applied = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "suggest_edit",
            {
                "file_id": row.id,
                "op": "insert_after",
                "line": 0,
                "expected": "one",
                "new_text": "mid",
                "apply": True,
            },
        )
    )
    assert applied["status"] == "accepted"
    tok = _login(test_client, user.email, "testpassword123")
    listed = test_client.get(
        f"/api/v1/files/{row.id}/suggestions",
        headers=_auth(tok),
    ).json()
    assert len(listed) == 1
    assert listed[0]["id"] == later.id
    assert listed[0]["line"] == 3
    assert listed[0]["base_sha256"] == applied["content_sha256"]


def test_add_relationship_helper():
    text = "---\ntitle: A\n---\nBody\n"
    updated = add_relationship(text, "follows", "Earlier")
    assert 'follows:' in updated
    assert "[[Earlier]]" in updated
    assert "title: A" in updated


@pytest.mark.asyncio
async def test_mcp_scope_enforcement_and_auto_apply(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "mcpspace@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"one\ntwo\n")
    await test_db_session.commit()

    _, read_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="read", scope="read"
    )
    _, propose_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="propose", scope="propose"
    )
    _, apply_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="apply", scope="apply"
    )
    await test_db_session.commit()

    listed = test_client.post(
        "/mcp",
        headers=_mcp_headers(read_key),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    ).json()
    read_names = {t["name"] for t in listed["result"]["tools"]}
    assert "search" in read_names
    assert "suggest_edit" not in read_names
    assert "create_note" not in read_names
    assert "update_note_meta" not in read_names

    blocked = _tools_call(
        test_client,
        read_key,
        "suggest_edit",
        {"file_id": row.id, "op": "replace", "line": 0, "expected": "one", "new_text": "uno"},
    )
    assert "error" in blocked or "propose" in json.dumps(blocked).lower()

    proposed = _tool_json(
        _tools_call(
            test_client,
            propose_key,
            "suggest_edit",
            {"file_id": row.id, "op": "replace", "line": 0, "expected": "one", "new_text": "uno"},
        )
    )
    assert proposed["status"] == "pending"
    tok = _login(test_client, user.email, "testpassword123")
    named = test_client.get(
        f"/api/v1/files/{row.id}/suggestions",
        headers=_auth(tok),
    ).json()
    assert named[0]["created_by_name"] == "propose"

    apply_blocked = _tools_call(
        test_client,
        propose_key,
        "suggest_edit",
        {
            "file_id": row.id,
            "op": "replace",
            "line": 1,
            "expected": "two",
            "new_text": "dos",
            "apply": True,
        },
    )
    assert "error" in apply_blocked or "apply" in json.dumps(apply_blocked).lower()

    applied = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "suggest_edit",
            {
                "file_id": row.id,
                "op": "replace",
                "line": 1,
                "expected": "two",
                "new_text": "dos",
                "apply": True,
            },
        )
    )
    assert applied["status"] == "accepted"

    created = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "create_note",
            {"path": "New.md", "content": "fresh\n"},
        )
    )
    assert created["path"] == "New.md"
    assert created["space_name"] == "Main"
    named = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "create_note",
            {"path": "Named.md", "content": "by name\n", "space": "Main"},
        )
    )
    assert named["space_id"] == space.id
    followed = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "create_note",
            {"path": "Follow.md", "content": "next\n", "follows": named["file_id"]},
        )
    )
    assert followed["content"] == "next\n"
    assert any(rel["type"] == "follows" and rel["note_id"] == named["file_id"] for rel in followed["relationships"])
    assert followed["space_id"] == space.id
    read = _tool_json(_tools_call(test_client, read_key, "read", {"file_id": row.id}))
    assert read["space_name"] == "Main"
    assert "follows:" not in read["content"]
    links = _tool_json(_tools_call(test_client, read_key, "links", {"file_id": row.id}))
    assert links["space_name"] == "Main"
    init = test_client.post(
        "/mcp",
        headers=_mcp_headers(read_key),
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
    assert "Main" in init["result"]["instructions"]
    assert space.id in init["result"]["instructions"]
    assert "(default)" in init["result"]["instructions"]
    assert "Search again before writing" in init["result"]["instructions"]

    denied = _tools_call(
        test_client,
        read_key,
        "create_note",
        {"path": "Nope.md", "content": "x\n"},
    )
    assert "error" in denied or "apply" in json.dumps(denied).lower()
