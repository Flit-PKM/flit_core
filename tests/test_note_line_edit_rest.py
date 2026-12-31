"""REST line edits: list/review only; propose is MCP-only."""

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from models.note_line_edit import LineEditSlot
from schemas.note import NoteCreate
from schemas.note_line_edit import NoteLineEditPropose
from service.note import create_note, get_note
from service.note_line_edit import list_line_edits, propose_line_edit
from service.user import create_user


@pytest.mark.asyncio
async def test_rest_post_edits_propose_not_available(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    note = await create_note(
        test_db_session,
        NoteCreate(
            title="T",
            content="line one",
            type="BASE",
            user_id=user.id,
        ),
    )
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": sample_user_data["password"]},
    )
    jwt = login.json()["access_token"]

    r = test_client.post(
        f"/api/notes/{note.id}/edits",
        json={
            "slot_kind": "line",
            "anchor": 0,
            "op": "replace",
            "expected": "line one",
            "new_text": "changed",
        },
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert r.status_code == status.HTTP_405_METHOD_NOT_ALLOWED


@pytest.mark.asyncio
async def test_put_note_body_keeps_unrelated_pending_edits(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    note = await create_note(
        test_db_session,
        NoteCreate(
            title="T",
            content="line0\nline1\nline2",
            type="BASE",
            user_id=user.id,
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=0, expected="line0", new_text="agent0"
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": sample_user_data["password"]},
    )
    jwt = login.json()["access_token"]

    r = test_client.put(
        f"/api/notes/{note.id}",
        json={"content": "line0-edited\nline1\nline2"},
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert r.status_code == status.HTTP_200_OK

    note = await get_note(test_db_session, note.id)
    assert note is not None
    assert note.content == "line0-edited\nline1\nline2"
    pending = await list_line_edits(test_db_session, note.id, user.id)
    assert len(pending) == 1
    assert pending[0].anchor == 2


@pytest.mark.asyncio
async def test_review_accept_returns_remaining_line_edits(
    test_client,
    test_db_session: AsyncSession,
    sample_user_data: dict,
):
    user_data = sample_user_data.copy()
    user_data["password_hash"] = get_password_hash(user_data.pop("password"))
    user = await create_user(test_db_session, user_data)
    note = await create_note(
        test_db_session,
        NoteCreate(
            title="T",
            content="line0\nline1\nline2",
            type="BASE",
            user_id=user.id,
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="insert_after",
            after_line=0,
            expected="line0",
            new_text="inserted",
        ),
    )
    await propose_line_edit(
        test_db_session,
        note.id,
        user.id,
        NoteLineEditPropose(
            op="replace", line=2, expected="line2", new_text="agent2"
        ),
    )
    await test_db_session.commit()

    login = test_client.post(
        "/api/auth/login-json",
        json={"email": sample_user_data["email"], "password": sample_user_data["password"]},
    )
    jwt = login.json()["access_token"]

    r = test_client.post(
        f"/api/notes/{note.id}/edits/review",
        json={
            "action": "accept",
            "slot_kind": LineEditSlot.INSERT_AFTER,
            "anchor": 0,
        },
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert r.status_code == status.HTTP_200_OK
    body = r.json()
    assert body["content"] == "line0\ninserted\nline1\nline2"
    assert body["pending_count"] == 1
    assert len(body["line_edits"]) == 1
    assert body["line_edits"][0]["slot_kind"] == "line"
    assert body["line_edits"][0]["anchor"] == 3
    assert body["line_edits"][0]["expected"] == "line2"
    assert body["line_edits"][0]["new_text"] == "agent2"