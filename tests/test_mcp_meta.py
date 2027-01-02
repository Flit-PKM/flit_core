"""MCP tags, relationships, body-relative lines, and suggestion shifting."""

from __future__ import annotations

import json

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from service.mcp_api_key import create_mcp_api_key
from service.space_access import set_api_key_spaces
from service.space_files import create_space, get_file, put_file
from service.space_parse import decode_note_bytes
from service.space_suggestions import list_suggestions, propose_suggestion
from service.user import create_user


def _login(test_client, email: str, password: str) -> str:
    response = test_client.post(
        "/api/auth/login-json", json={"email": email, "password": password}
    )
    assert response.status_code == 200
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


def _tool_json(data: dict):
    assert "result" in data, data
    return json.loads(data["result"]["content"][0]["text"])


def _tool_error(data: dict) -> str:
    if "error" in data:
        return json.dumps(data["error"])
    result = data.get("result") or {}
    if result.get("isError"):
        return json.dumps(result)
    raise AssertionError(data)


def _initialize(test_client, token: str) -> str:
    response = test_client.post(
        "/mcp",
        headers=_mcp_headers(token),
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
    )
    assert response.status_code == 200
    return response.json()["result"]["instructions"]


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
async def test_initialize_lists_tags_for_allowed_spaces(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "init-tags@example.com")
    visible = await create_space(test_db_session, user.id, "Visible")
    hidden = await create_space(test_db_session, user.id, "Hidden")
    await put_file(
        test_db_session, visible.id, "A.md", b"---\ntags:\n  - project\n---\nA\n"
    )
    await put_file(
        test_db_session, visible.id, "B.md", b"---\ntags:\n  - project\n  - rare\n---\nB\n"
    )
    await put_file(
        test_db_session, hidden.id, "C.md", b"---\ntags:\n  - secret\n---\nC\n"
    )
    key_row, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="reader", scope="read"
    )
    await set_api_key_spaces(test_db_session, user.id, key_row.id, [visible.id])
    await test_db_session.commit()

    instructions = _initialize(test_client, api_key)
    assert "Tags:" in instructions
    assert "- project" in instructions
    assert "- rare" in instructions
    assert instructions.index("- project") < instructions.index("- rare")
    assert "secret" not in instructions
    assert "There are no tags yet." not in instructions
    assert "Reuse the tags listed when you connect" in instructions
    lowered = instructions.lower()
    assert "wikilink" not in lowered
    assert "frontmatter" not in lowered
    assert "obsidian" not in lowered


@pytest.mark.asyncio
async def test_initialize_says_when_there_are_no_tags(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "init-empty-tags@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    await put_file(test_db_session, space.id, "Note.md", b"plain\n")
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="reader", scope="read"
    )
    await test_db_session.commit()
    instructions = _initialize(test_client, api_key)
    assert "There are no tags yet." in instructions


@pytest.mark.asyncio
async def test_initialize_caps_tags_at_100(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "init-cap-tags@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    for index in range(101):
        await put_file(
            test_db_session,
            space.id,
            f"N{index}.md",
            f"---\ntags:\n  - tag{index:03d}\n---\nbody\n".encode(),
        )
    _, api_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="reader", scope="read"
    )
    await test_db_session.commit()
    instructions = _initialize(test_client, api_key)
    listed = [line[2:] for line in instructions.splitlines() if line.startswith("- tag")]
    assert len(listed) == 100


@pytest.mark.asyncio
async def test_create_read_and_update_meta(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "meta-crud@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    earlier = await put_file(test_db_session, space.id, "Earlier.md", b"earlier\n")
    await test_db_session.commit()
    _, apply_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="apply", scope="apply"
    )
    _, read_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="read", scope="read"
    )
    await test_db_session.commit()

    created = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "create_note",
            {
                "path": "New.md",
                "content": "Hello #inline\n",
                "tags": ["project"],
                "relationships": [{"type": "supports", "note_id": earlier.id}],
            },
        )
    )
    assert created["content"] == "Hello #inline\n"
    assert "---" not in created["content"]
    assert "project" in created["tags"]
    assert "inline" in created["tags"]
    assert created["relationships"] == [
        {"type": "supports", "note_id": earlier.id, "title": "Earlier"}
    ]

    rejected = _tools_call(
        test_client,
        apply_key,
        "create_note",
        {"path": "Bad.md", "content": "---\ntags:\n  - x\n---\nNope\n"},
    )
    err = _tool_error(rejected).lower()
    assert "tags" in err and "relationships" in err

    read = _tool_json(
        _tools_call(test_client, read_key, "read", {"file_id": created["file_id"]})
    )
    assert read["content"] == "Hello #inline\n"
    assert set(read["tags"]) >= {"project", "inline"}

    updated = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "update_note_meta",
            {
                "file_id": created["file_id"],
                "add_tags": ["review"],
                "remove_tags": ["project"],
                "add_relationships": [{"type": "related", "note_id": earlier.id}],
                "remove_relationships": [{"type": "supports", "note_id": earlier.id}],
            },
        )
    )
    assert "review" in updated["tags"]
    assert "project" not in updated["tags"]
    assert updated["relationships"] == [
        {"type": "related", "note_id": earlier.id, "title": "Earlier"}
    ]
    row = await get_file(test_db_session, space.id, created["file_id"])
    raw = decode_note_bytes(row.raw_bytes)
    assert "tags:" in raw
    assert "related:" in raw
    assert "supports:" not in raw


@pytest.mark.asyncio
async def test_update_note_meta_scope_gating(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "meta-scope@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"body\n")
    await test_db_session.commit()
    _, read_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="read", scope="read"
    )
    _, propose_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="propose", scope="propose"
    )
    await test_db_session.commit()

    for token in (read_key, propose_key):
        listed = test_client.post(
            "/mcp",
            headers=_mcp_headers(token),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ).json()
        names = {tool["name"] for tool in listed["result"]["tools"]}
        assert "update_note_meta" not in names
        denied = _tools_call(
            test_client,
            token,
            "update_note_meta",
            {"file_id": row.id, "add_tags": ["x"]},
        )
        assert "apply" in _tool_error(denied).lower()


@pytest.mark.asyncio
async def test_suggest_edit_and_review_use_body_lines(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "body-lines@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(
        test_db_session,
        space.id,
        "Note.md",
        b"---\ntags:\n  - project\n---\nalpha\nbeta\n",
    )
    await test_db_session.commit()
    _, apply_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="apply", scope="apply"
    )
    await test_db_session.commit()

    read = _tool_json(_tools_call(test_client, apply_key, "read", {"file_id": row.id}))
    assert read["content"] == "alpha\nbeta\n"

    proposed = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "suggest_edit",
            {
                "file_id": row.id,
                "op": "replace",
                "line": 1,
                "expected": "beta",
                "new_text": "BETA",
            },
        )
    )
    assert proposed["status"] == "pending"
    listed = _tool_json(
        _tools_call(test_client, apply_key, "review", {"action": "list", "file_id": row.id})
    )
    assert listed["suggestions"][0]["line"] == 1
    assert listed["suggestions"][0]["expected"] == "beta"

    tok = _login(test_client, user.email, "testpassword123")
    web = test_client.get(
        f"/api/v1/files/{row.id}/suggestions",
        headers={"Authorization": f"Bearer {tok}"},
    ).json()
    assert web[0]["line"] == 5
    assert web[0]["expected"] == "beta"

    wrong = _tools_call(
        test_client,
        apply_key,
        "suggest_edit",
        {
            "file_id": row.id,
            "op": "replace",
            "line": 5,
            "expected": "beta",
            "new_text": "nope",
        },
    )
    assert "error" in wrong or (wrong.get("result") or {}).get("isError")


@pytest.mark.asyncio
async def test_meta_change_shifts_pending_suggestions(
    mcp_enabled, test_client, test_db_session: AsyncSession
):
    user = await _owner(test_db_session, "meta-shift@example.com")
    space = await create_space(test_db_session, user.id, "Main")
    row = await put_file(test_db_session, space.id, "Note.md", b"alpha\nbeta\n")
    pending = await propose_suggestion(
        test_db_session,
        space.id,
        row.id,
        op="replace",
        line=1,
        expected="beta",
        new_text="BETA",
        created_by="test",
    )
    await test_db_session.commit()
    _, apply_key = await create_mcp_api_key(
        test_db_session, user_id=user.id, name="apply", scope="apply"
    )
    await test_db_session.commit()

    updated = _tool_json(
        _tools_call(
            test_client,
            apply_key,
            "update_note_meta",
            {"file_id": row.id, "add_tags": ["project"]},
        )
    )
    assert "project" in updated["tags"]
    kept = await list_suggestions(test_db_session, space.id, row.id)
    assert len(kept) == 1
    assert kept[0].id == pending.id
    assert kept[0].expected == "beta"
    assert kept[0].line > 1

    listed = _tool_json(
        _tools_call(test_client, apply_key, "review", {"action": "list", "file_id": row.id})
    )
    assert listed["suggestions"][0]["line"] == 1

    tok = _login(test_client, user.email, "testpassword123")
    web = test_client.put(
        f"/api/v1/files/{row.id}",
        content=b"---\ntags:\n  - project\nrelated:\n  - \"[[Other]]\"\n---\nalpha\nbeta\n",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert web.status_code == 200
    kept = await list_suggestions(test_db_session, space.id, row.id)
    assert len(kept) == 1
    assert kept[0].id == pending.id
    accepted = test_client.post(
        f"/api/v1/suggestions/{pending.id}/accept",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert accepted.json()["status"] == "accepted"
    body = test_client.get(
        f"/api/v1/files/{row.id}",
        headers={"Authorization": f"Bearer {tok}"},
    ).json()["content"]
    assert "BETA" in body
