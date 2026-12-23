"""V2 notes + proposal smoke tests."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from service.note_markdown import compose_note_body
from service.note_persistence import create_note_row
from auth.password import get_password_hash
from service.user import create_user


@pytest.mark.asyncio
async def test_create_note_v2_api(test_client, test_db_session: AsyncSession):
    await create_user(
        test_db_session,
        {
            "username": "v2user",
            "email": "v2@test.com",
            "password_hash": get_password_hash("password12345"),
            "is_active": True,
            "is_verified": True,
        },
    )
    await test_db_session.commit()

    r = test_client.post(
        "/api/auth/login-json",
        json={"email": "v2@test.com", "password": "password12345"},
    )
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    body = compose_note_body(markdown_body="Hello v2", title="Hello", status="draft")
    r2 = test_client.post(
        "/api/v2/notes",
        json={"body": body},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 201, r2.text
    data = r2.json()
    assert data["title"] == "Hello"
    assert "Hello v2" in data["body"]


@pytest.mark.asyncio
async def test_proposal_accept_flow(test_client, test_db_session: AsyncSession):
    user = await create_user(
        test_db_session,
        {
            "username": "prop",
            "email": "prop@test.com",
            "password_hash": get_password_hash("password12345"),
            "is_active": True,
            "is_verified": True,
        },
    )
    body = compose_note_body(markdown_body="Line one", title="P", status="review")
    note = await create_note_row(
        test_db_session, user_id=user.id, body=body, actor="user"
    )
    from ids import new_id
    from models.proposal import Proposal, ProposalState
    from service.diff import make_unified_diff

    new_body = compose_note_body(
        markdown_body="Line one\nLine two", title="P", status="review"
    )
    prop = Proposal(
        id=new_id(),
        user_id=user.id,
        note_id=note.id,
        base_version=note.version,
        patch=make_unified_diff(note.body, new_body),
        reason="add line",
        state=ProposalState.PENDING,
        author="agent:test",
    )
    test_db_session.add(prop)
    await test_db_session.commit()

    r = test_client.post(
        "/api/auth/login-json",
        json={"email": "prop@test.com", "password": "password12345"},
    )
    token = r.json()["access_token"]
    r2 = test_client.get(
        f"/api/v2/proposals/{prop.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r2.status_code == 200, r2.text
    assert "proposed_body" in r2.json()
    r3 = test_client.post(
        f"/api/v2/proposals/{prop.id}/accept",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["state"] == "accepted"