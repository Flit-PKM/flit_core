"""V2 follow-up: undo, stale accept, list/search filters, new endpoints, hard-delete."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from ids import new_id
from models.category import Category
from models.comment import Comment
from flit_mcp.auth.context import McpAuthContext
from service.mcp_write import _apply_allowed
from models.connected_app import ConnectedApp
from models.event import Event
from models.note_category import NoteCategory
from models.note_version import NoteVersion
from models.proposal import Proposal, ProposalState
from service.diff import make_unified_diff
from service.note_markdown import compose_note_body
from service.note_persistence import create_note_row, save_note_body
from service.oauth import issue_tokens_for_connected_app
from service.user import create_user
from service.user_hard_delete import hard_delete_user


async def _user(session: AsyncSession, email: str):
    return await create_user(
        session,
        {
            "username": email.split("@")[0],
            "email": email,
            "password_hash": get_password_hash("password12345"),
            "is_active": True,
            "is_verified": True,
        },
    )


def _login(client, email: str) -> str:
    r = client.post(
        "/api/auth/login-json",
        json={"email": email, "password": "password12345"},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.mark.asyncio
async def test_undo_then_save_does_not_clash(test_client, test_db_session: AsyncSession):
    user = await _user(test_db_session, "undo@test.com")
    body1 = compose_note_body(markdown_body="one", title="U", status="draft")
    note = await create_note_row(test_db_session, user_id=user.id, body=body1, actor="user")
    body2 = compose_note_body(markdown_body="two", title="U", status="draft")
    await save_note_body(test_db_session, note, body=body2, actor="user")
    await test_db_session.commit()

    token = _login(test_client, "undo@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    undone = test_client.post(f"/api/v2/notes/{note.id}/undo", headers=headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["version"] == 1
    body3 = compose_note_body(markdown_body="three", title="U", status="draft")
    saved = test_client.patch(
        f"/api/v2/notes/{note.id}",
        json={"body": body3, "base_version": 1},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 2
    assert "three" in saved.json()["body"]


@pytest.mark.asyncio
async def test_stale_proposal_accept_does_not_overwrite(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "stale@test.com")
    body = compose_note_body(markdown_body="base", title="S", status="review")
    note = await create_note_row(test_db_session, user_id=user.id, body=body, actor="user")
    proposed = compose_note_body(markdown_body="from proposal", title="S", status="review")
    prop = Proposal(
        id=new_id(),
        user_id=user.id,
        note_id=note.id,
        base_version=note.version,
        patch=make_unified_diff(note.body, proposed),
        reason="stale",
        state=ProposalState.PENDING,
        author="agent:test",
    )
    test_db_session.add(prop)
    newer = compose_note_body(markdown_body="newer text", title="S", status="review")
    await save_note_body(test_db_session, note, body=newer, actor="user")
    note_id = note.id
    proposal_id = prop.id
    await test_db_session.commit()

    token = _login(test_client, "stale@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    r = test_client.post(f"/api/v2/proposals/{proposal_id}/accept", headers=headers)
    assert r.status_code == 409, r.text
    got = test_client.get(f"/api/v2/notes/{note_id}", headers=headers)
    assert "newer text" in got.json()["body"]
    assert "from proposal" not in got.json()["body"]


@pytest.mark.asyncio
async def test_list_paging_applies_status_before_limit(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "page@test.com")
    live = compose_note_body(markdown_body="live", title="Live", status="draft")
    archived = compose_note_body(markdown_body="old", title="Old", status="archived")
    await create_note_row(test_db_session, user_id=user.id, body=live, actor="user")
    await create_note_row(test_db_session, user_id=user.id, body=archived, actor="user")
    await test_db_session.commit()

    token = _login(test_client, "page@test.com")
    r = test_client.get(
        "/api/v2/notes?limit=1",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["status"] == "draft"


@pytest.mark.asyncio
async def test_search_applies_tag_status_and_notebook_together(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "filt@test.com")
    match = compose_note_body(
        markdown_body="alpha unique-token",
        title="Match",
        status="review",
        notebook="Work",
        tags=["inbox"],
    )
    other = compose_note_body(
        markdown_body="alpha unique-token",
        title="Other",
        status="draft",
        notebook="Home",
        tags=["inbox"],
    )
    await create_note_row(test_db_session, user_id=user.id, body=match, actor="user")
    await create_note_row(test_db_session, user_id=user.id, body=other, actor="user")
    await test_db_session.commit()

    token = _login(test_client, "filt@test.com")
    r = test_client.get(
        "/api/v2/notes",
        params={
            "search": "unique-token",
            "status": "review",
            "notebook": "Work",
            "tags": "inbox",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["title"] == "Match"


@pytest.mark.asyncio
async def test_note_versions_proposals_and_comments(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "hist@test.com")
    body = compose_note_body(markdown_body="v1", title="H", status="draft")
    note = await create_note_row(test_db_session, user_id=user.id, body=body, actor="user")
    body2 = compose_note_body(markdown_body="v2", title="H", status="done")
    await save_note_body(test_db_session, note, body=body2, actor="user")
    prop = Proposal(
        id=new_id(),
        user_id=user.id,
        note_id=note.id,
        base_version=2,
        patch=make_unified_diff(body2, compose_note_body(markdown_body="v3", title="H")),
        reason="next",
        state=ProposalState.PENDING,
        author="agent:test",
    )
    test_db_session.add(prop)
    await test_db_session.commit()

    token = _login(test_client, "hist@test.com")
    headers = {"Authorization": f"Bearer {token}"}

    versions = test_client.get(f"/api/v2/notes/{note.id}/versions", headers=headers)
    assert versions.status_code == 200, versions.text
    assert [v["version"] for v in versions.json()["versions"]] == [2, 1]

    diff = test_client.get(
        f"/api/v2/notes/{note.id}/versions/2/diff",
        headers=headers,
    )
    assert diff.status_code == 200, diff.text
    assert "v2" in diff.json()["unified_diff"]

    props = test_client.get(f"/api/v2/notes/{note.id}/proposals", headers=headers)
    assert props.status_code == 200, props.text
    assert props.json()["proposals"][0]["id"] == prop.id

    created = test_client.post(
        "/api/v2/comments",
        json={"note_id": note.id, "body": "looks good"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    listed = test_client.get(
        f"/api/v2/comments?note_id={note.id}",
        headers=headers,
    )
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == cid
    patched = test_client.patch(
        f"/api/v2/comments/{cid}",
        json={"resolved": True},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["resolved"] is True

    events = test_client.get("/api/v2/events?since=0", headers=headers)
    types = {e["type"] for e in events.json()["events"]}
    assert "note.status_changed" in types


@pytest.mark.asyncio
async def test_tags_reconcile_to_categories(test_db_session: AsyncSession):
    user = await _user(test_db_session, "tags@test.com")
    body = compose_note_body(
        markdown_body="tagged", title="T", status="draft", tags=["inbox"]
    )
    note = await create_note_row(test_db_session, user_id=user.id, body=body, actor="user")
    await test_db_session.commit()
    cat = (
        await test_db_session.execute(
            select(Category).where(Category.user_id == user.id, Category.name == "inbox")
        )
    ).scalar_one()
    link = await test_db_session.get(NoteCategory, (note.id, cat.id))
    assert link is not None
    assert link.is_deleted is False


@pytest.mark.asyncio
async def test_sync_pull_and_events_use_connected_app_token(
    test_client, test_db_session: AsyncSession, monkeypatch
):
    monkeypatch.setattr("service.billing.is_billing_configured", lambda: False)
    user = await _user(test_db_session, "sync@test.com")
    body = compose_note_body(markdown_body="sync me", title="Sy", status="draft")
    note = await create_note_row(test_db_session, user_id=user.id, body=body, actor="user")
    app = ConnectedApp(
        user_id=user.id,
        app_slug="flit",
        device_name="phone",
        platform="android",
        app_version="1",
    )
    test_db_session.add(app)
    await test_db_session.flush()
    access, _ = await issue_tokens_for_connected_app(test_db_session, app.id, user.id)
    await test_db_session.commit()
    headers = {"Authorization": f"Bearer {access.token}"}

    pulled = test_client.get("/api/v2/sync/notes", headers=headers)
    assert pulled.status_code == 200, pulled.text
    ids = {row["id"] for row in pulled.json()["notes"]}
    assert note.id in ids

    events = test_client.get("/api/v2/sync/events?since_seq=0", headers=headers)
    assert events.status_code == 200, events.text
    assert events.json()["events"]

    jwt = _login(test_client, "sync@test.com")
    denied = test_client.get(
        "/api/v2/sync/events?since_seq=0",
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert denied.status_code == 401


def test_apply_tag_grant_is_enforced():
    ctx = McpAuthContext(
        user_id=1,
        scopes_raw="notes:read notes:propose notes:apply apply:tag=inbox",
        auth_method="mcp_api_key",
    )
    allowed = compose_note_body(
        markdown_body="x", title="A", status="draft", tags=["inbox"]
    )
    denied = compose_note_body(
        markdown_body="x", title="B", status="draft", tags=["other"]
    )
    assert _apply_allowed(ctx, allowed) is True
    assert _apply_allowed(ctx, denied) is False


@pytest.mark.asyncio
async def test_hard_delete_removes_v2_agent_rows(test_db_session: AsyncSession):
    user = await _user(test_db_session, "gone@test.com")
    body = compose_note_body(markdown_body="bye", title="G", status="draft")
    note = await create_note_row(test_db_session, user_id=user.id, body=body, actor="user")
    test_db_session.add(
        Comment(
            id=new_id(),
            user_id=user.id,
            note_id=note.id,
            body="c",
            author="user",
        )
    )
    test_db_session.add(
        Proposal(
            id=new_id(),
            user_id=user.id,
            note_id=note.id,
            base_version=1,
            full_content=body,
            reason="p",
            state=ProposalState.PENDING,
            author="agent:test",
        )
    )
    await test_db_session.commit()
    uid = user.id
    nid = note.id

    await hard_delete_user(test_db_session, uid)
    await test_db_session.commit()

    assert (
        await test_db_session.execute(select(Comment).where(Comment.user_id == uid))
    ).scalar_one_or_none() is None
    assert (
        await test_db_session.execute(select(Proposal).where(Proposal.user_id == uid))
    ).scalar_one_or_none() is None
    assert (
        await test_db_session.execute(select(Event).where(Event.user_id == uid))
    ).scalar_one_or_none() is None
    assert (
        await test_db_session.execute(
            select(NoteVersion).where(NoteVersion.note_id == nid)
        )
    ).scalar_one_or_none() is None
