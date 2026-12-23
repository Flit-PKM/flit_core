"""V2 categories, relationships, and note-category links."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from service.note_markdown import compose_note_body, parse_note_body
from service.note_persistence import create_note_row
from service.user import create_user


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
async def test_category_crud_and_note_link_updates_tags(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "graph@test.com")
    note = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="body", title="G", status="draft"),
        actor="user",
    )
    note_id = note.id
    await test_db_session.commit()
    token = _login(test_client, "graph@test.com")
    headers = {"Authorization": f"Bearer {token}"}

    created = test_client.post(
        "/api/v2/categories", json={"name": "Work"}, headers=headers
    )
    assert created.status_code == 201, created.text
    cat_id = created.json()["id"]
    assert len(cat_id) == 26

    listed = test_client.get("/api/v2/categories", headers=headers)
    assert listed.status_code == 200
    assert any(c["id"] == cat_id for c in listed.json())

    renamed = test_client.patch(
        f"/api/v2/categories/{cat_id}",
        json={"name": "Office"},
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Office"

    attached = test_client.post(
        "/api/v2/note-categories",
        json={"note_id": note_id, "category_id": cat_id},
        headers=headers,
    )
    assert attached.status_code == 201, attached.text

    note_cats = test_client.get(
        f"/api/v2/notes/{note_id}/categories", headers=headers
    )
    assert note_cats.status_code == 200
    assert note_cats.json()[0]["name"] == "Office"

    got = test_client.get(f"/api/v2/notes/{note_id}", headers=headers)
    assert "Office" in parse_note_body(got.json()["body"]).tags

    detached = test_client.delete(
        f"/api/v2/note-categories/{note_id}/{cat_id}", headers=headers
    )
    assert detached.status_code == 204, detached.text
    got2 = test_client.get(f"/api/v2/notes/{note_id}", headers=headers)
    assert "Office" not in parse_note_body(got2.json()["body"]).tags

    deleted = test_client.delete(f"/api/v2/categories/{cat_id}", headers=headers)
    assert deleted.status_code == 204
    missing = test_client.get(f"/api/v2/categories/{cat_id}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_frontmatter_tag_creates_category(
    test_client, test_db_session: AsyncSession
):
    await _user(test_db_session, "tagcat@test.com")
    await test_db_session.commit()
    token = _login(test_client, "tagcat@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    body = compose_note_body(
        markdown_body="tagged", title="T", status="draft", tags=["inbox"]
    )
    created = test_client.post("/api/v2/notes", json={"body": body}, headers=headers)
    assert created.status_code == 201, created.text
    note_id = created.json()["id"]
    cats = test_client.get("/api/v2/categories", headers=headers)
    assert any(c["name"] == "inbox" for c in cats.json())
    linked = test_client.get(f"/api/v2/notes/{note_id}/categories", headers=headers)
    assert linked.json()[0]["name"] == "inbox"


@pytest.mark.asyncio
async def test_relationship_crud(test_client, test_db_session: AsyncSession):
    user = await _user(test_db_session, "rel@test.com")
    a = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="a", title="A"),
        actor="user",
    )
    b = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="b", title="B"),
        actor="user",
    )
    a_id, b_id = a.id, b.id
    await test_db_session.commit()
    token = _login(test_client, "rel@test.com")
    headers = {"Authorization": f"Bearer {token}"}

    created = test_client.post(
        "/api/v2/relationships",
        json={"note_a_id": a_id, "note_b_id": b_id, "type": "RELATED_TO"},
        headers=headers,
    )
    assert created.status_code == 201, created.text

    listed = test_client.get(
        f"/api/v2/relationships?note_id={a_id}", headers=headers
    )
    assert listed.status_code == 200
    assert listed.json()[0]["note_b_id"] == b_id

    patched = test_client.patch(
        f"/api/v2/relationships/{a_id}/{b_id}",
        json={"type": "REFERENCES"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["type"] == "REFERENCES"

    note_rels = test_client.get(
        f"/api/v2/notes/{a_id}/relationships", headers=headers
    )
    assert note_rels.status_code == 200
    assert note_rels.json()[0]["type"] == "REFERENCES"

    deleted = test_client.delete(
        f"/api/v2/relationships/{a_id}/{b_id}", headers=headers
    )
    assert deleted.status_code == 204
    missing = test_client.get(
        f"/api/v2/relationships/{a_id}/{b_id}", headers=headers
    )
    assert missing.status_code == 404
