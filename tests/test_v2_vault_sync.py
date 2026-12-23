"""V2 vault markdown ZIP and connected-app graph sync."""

from __future__ import annotations

import io
import zipfile

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from models.category import Category
from models.connected_app import ConnectedApp
from models.note import Note
from models.relationship import Relationship, RelationshipType
from schemas.relationship import RelationshipCreate
from service.note_markdown import compose_note_body, parse_note_body
from service.note_persistence import create_note_row
from service.oauth import issue_tokens_for_connected_app
from service.relationship import create_relationship
from service.user import create_user
from service.vault_markdown import make_link_key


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


async def _sync_headers(session: AsyncSession, user_id: int, monkeypatch) -> dict[str, str]:
    monkeypatch.setattr("service.billing.is_billing_configured", lambda: False)
    app = ConnectedApp(
        user_id=user_id,
        app_slug="flit",
        device_name="phone",
        platform="android",
        app_version="1",
    )
    session.add(app)
    await session.flush()
    access, _ = await issue_tokens_for_connected_app(session, app.id, user_id)
    await session.commit()
    return {"Authorization": f"Bearer {access.token}"}


@pytest.mark.asyncio
async def test_vault_export_import_round_trip(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "vault@test.com")
    alpha = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(
            markdown_body="Alpha body", title="Alpha", status="draft", tags=["Work"]
        ),
        actor="user",
    )
    beta = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="Beta body", title="Beta", status="done"),
        actor="user",
    )
    await create_relationship(
        test_db_session,
        RelationshipCreate(
            note_a_id=alpha.id, note_b_id=beta.id, type=RelationshipType.RELATED_TO
        ),
        user.id,
    )
    alpha_id, beta_id, alpha_title = alpha.id, beta.id, alpha.title
    await test_db_session.commit()

    token = _login(test_client, "vault@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    exported = test_client.get("/api/v2/vault/markdown-export", headers=headers)
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/zip")

    zf = zipfile.ZipFile(io.BytesIO(exported.content))
    names = zf.namelist()
    assert make_link_key(alpha_title, alpha_id) + ".md" in names
    md = zf.read(make_link_key(alpha_title, alpha_id) + ".md").decode("utf-8")
    fm = yaml.safe_load(md.split("---\n")[1])
    assert fm["title"] == "Alpha"
    assert fm["status"] == "draft"
    assert "Work" in fm["tags"]
    assert "Work" in fm["categories"]
    assert "## Relationships" in md
    assert f"[[{make_link_key('Beta', beta_id)}]]" in md

    imported = test_client.post(
        "/api/v2/vault/markdown-import",
        headers=headers,
        files={"file": ("roundtrip.zip", exported.content, "application/zip")},
    )
    assert imported.status_code == 200, imported.text
    data = imported.json()
    assert data["notes_imported"] == 2
    assert data["relationships_imported"] == 1

    notes = (
        await test_db_session.execute(select(Note).where(Note.user_id == user.id))
    ).scalars().all()
    assert len(notes) == 4
    copies = [n for n in notes if n.id not in {alpha_id, beta_id}]
    assert all("## Relationships" not in n.body for n in copies)
    assert any("Work" in parse_note_body(n.body).tags for n in copies)

    rels = (
        await test_db_session.execute(
            select(Relationship).where(Relationship.is_deleted == False)
        )
    ).scalars().all()
    assert len(rels) == 2


@pytest.mark.asyncio
async def test_vault_import_is_insert_only_and_rejects_nested_zip(
    test_client, test_db_session: AsyncSession
):
    user = await _user(test_db_session, "import@test.com")
    await test_db_session.commit()
    token = _login(test_client, "import@test.com")
    headers = {"Authorization": f"Bearer {token}"}
    md = "---\ntitle: Dup\ncategories:\n  - inbox\nstatus: PUBLISHED\n---\nbody\n"
    for _ in range(2):
        r = test_client.post(
            "/api/v2/vault/markdown-import",
            headers=headers,
            files={"file": ("dup.md", md.encode("utf-8"), "text/markdown")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["notes_imported"] == 1

    notes = (
        await test_db_session.execute(
            select(Note).where(Note.user_id == user.id, Note.title == "Dup")
        )
    ).scalars().all()
    assert len(notes) == 2
    assert all(parse_note_body(n.body).status == "done" for n in notes)
    cat = (
        await test_db_session.execute(
            select(Category).where(Category.user_id == user.id, Category.name == "inbox")
        )
    ).scalar_one()
    assert cat is not None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes/My Idea.md", "---\ntitle: x\n---\nbody")
    bad = test_client.post(
        "/api/v2/vault/markdown-import",
        headers=headers,
        files={"file": ("bad.zip", buf.getvalue(), "application/zip")},
    )
    assert bad.status_code == 400
    assert "root .md" in bad.json()["detail"]


@pytest.mark.asyncio
async def test_graph_sync_pull_and_push(
    test_client, test_db_session: AsyncSession, monkeypatch
):
    user = await _user(test_db_session, "gsync@test.com")
    note_a = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="a", title="A", status="draft"),
        actor="user",
    )
    note_b = await create_note_row(
        test_db_session,
        user_id=user.id,
        body=compose_note_body(markdown_body="b", title="B", status="draft"),
        actor="user",
    )
    note_a_id, note_b_id = note_a.id, note_b.id
    headers = await _sync_headers(test_db_session, user.id, monkeypatch)

    created = test_client.post(
        "/api/v2/sync/categories/push",
        headers=headers,
        json=[{"name": "Projects"}],
    )
    assert created.status_code == 200, created.text
    cat = created.json()[0]
    assert cat["status"] == "created"
    cat_id, cat_version = cat["id"], cat["version"]

    linked = test_client.post(
        "/api/v2/sync/note-categories/push",
        headers=headers,
        json=[{"note_id": note_a_id, "category_id": cat_id}],
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()[0]["status"] == "created"

    rel = test_client.post(
        "/api/v2/sync/relationships/push",
        headers=headers,
        json=[
            {
                "note_a_id": note_a_id,
                "note_b_id": note_b_id,
                "type": "REFERENCES",
            }
        ],
    )
    assert rel.status_code == 200, rel.text
    assert rel.json()[0]["status"] == "created"
    rel_version = rel.json()[0]["version"]

    pulled_cats = test_client.get("/api/v2/sync/categories", headers=headers)
    assert pulled_cats.status_code == 200
    assert any(c["id"] == cat_id for c in pulled_cats.json()["categories"])

    pulled_links = test_client.get("/api/v2/sync/note-categories", headers=headers)
    assert any(
        row["note_id"] == note_a_id and row["category_id"] == cat_id
        for row in pulled_links.json()["note_categories"]
    )

    pulled_rels = test_client.get("/api/v2/sync/relationships", headers=headers)
    assert any(
        row["note_a_id"] == note_a_id and row["type"] == "REFERENCES"
        for row in pulled_rels.json()["relationships"]
    )

    stale = test_client.post(
        "/api/v2/sync/categories/push",
        headers=headers,
        json=[{"id": cat_id, "version": cat_version - 1, "name": "Nope"}],
    )
    assert stale.status_code == 409

    deleted = test_client.post(
        "/api/v2/sync/relationships/push",
        headers=headers,
        json=[
            {
                "note_a_id": note_a_id,
                "note_b_id": note_b_id,
                "version": rel_version,
                "is_deleted": True,
            }
        ],
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()[0]["status"] == "deleted"

    after = test_client.get("/api/v2/sync/relationships", headers=headers)
    match = next(
        row
        for row in after.json()["relationships"]
        if row["note_a_id"] == note_a_id and row["note_b_id"] == note_b_id
    )
    assert match["is_deleted"] is True

    jwt = _login(test_client, "gsync@test.com")
    denied = test_client.get(
        "/api/v2/sync/categories",
        headers={"Authorization": f"Bearer {jwt}"},
    )
    assert denied.status_code == 401
