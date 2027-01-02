"""Space HTTP API: CRUD, files, links, search, import, ownership."""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from auth.password import get_password_hash
from service.user import create_user


def _login(test_client, email: str, password: str) -> str:
    r = test_client.post("/api/auth/login-json", json={"email": email, "password": password})
    assert r.status_code == status.HTTP_200_OK
    return r.json()["access_token"]


async def _user(session: AsyncSession, email: str, username: str):
    user = await create_user(
        session,
        {
            "username": username,
            "email": email,
            "password_hash": get_password_hash("testpassword123"),
            "is_active": True,
            "is_verified": True,
        },
    )
    await session.commit()
    return user


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_space_crud_and_ownership(test_client, test_db_session: AsyncSession):
    owner = await _user(test_db_session, "owner@example.com", "owner")
    other = await _user(test_db_session, "other@example.com", "other")
    owner_tok = _login(test_client, owner.email, "testpassword123")
    other_tok = _login(test_client, other.email, "testpassword123")

    created = test_client.post(
        "/api/v1/spaces", json={"name": "Main"}, headers=_auth(owner_tok)
    )
    assert created.status_code == 201
    space_id = created.json()["id"]

    listed = test_client.get("/api/v1/spaces", headers=_auth(owner_tok))
    assert listed.status_code == 200
    assert [v["id"] for v in listed.json()] == [space_id]

    renamed = test_client.patch(
        f"/api/v1/spaces/{space_id}",
        json={"name": "Work"},
        headers=_auth(owner_tok),
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Work"

    stolen = test_client.get("/api/v1/spaces", headers=_auth(other_tok))
    assert stolen.json() == []
    forbidden = test_client.patch(
        f"/api/v1/spaces/{space_id}",
        json={"name": "Nope"},
        headers=_auth(other_tok),
    )
    assert forbidden.status_code == 404

    deleted = test_client.delete(f"/api/v1/spaces/{space_id}", headers=_auth(owner_tok))
    assert deleted.status_code == 204
    assert test_client.get("/api/v1/spaces", headers=_auth(owner_tok)).json() == []


@pytest.mark.asyncio
async def test_file_write_read_concurrency_rename_delete_append(
    test_client, test_db_session: AsyncSession
):
    owner = await _user(test_db_session, "files@example.com", "files")
    other = await _user(test_db_session, "spy@example.com", "spy")
    tok = _login(test_client, owner.email, "testpassword123")
    spy = _login(test_client, other.email, "testpassword123")
    space_id = test_client.post(
        "/api/v1/spaces", json={"name": "Main"}, headers=_auth(tok)
    ).json()["id"]

    created = test_client.post(
        "/api/v1/files",
        params={"path": "Alpha.md", "space_id": space_id},
        content=b"---\ntitle: Alpha\n---\nHello searchme\n",
        headers={**_auth(tok), "Content-Type": "text/markdown"},
    )
    assert created.status_code == 201
    file_id = created.json()["id"]
    sha = created.json()["content_sha256"]

    listed = test_client.get("/api/v1/files", headers=_auth(tok))
    assert listed.status_code == 200
    assert listed.json()[0]["path"] == "Alpha.md"
    assert listed.json()[0]["id"] == file_id
    assert listed.json()[0]["space_id"] == space_id
    assert listed.json()[0]["pinned"] is False
    assert listed.json()[0]["color"] is None
    assert listed.json()[0]["tags"] == []
    assert listed.json()[0]["updated_at"]

    by_id = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok))
    assert by_id.json()["content"].endswith("Hello searchme\n")

    mismatch = test_client.put(
        f"/api/v1/files/{file_id}",
        params={"base_sha256": "0" * 64},
        content=b"changed\n",
        headers=_auth(tok),
    )
    assert mismatch.status_code == 409

    updated = test_client.put(
        f"/api/v1/files/{file_id}",
        params={"base_sha256": sha},
        content=b"---\ntitle: Alpha\n---\nHello searchme again\n",
        headers=_auth(tok),
    )
    assert updated.status_code == 200

    renamed = test_client.patch(
        f"/api/v1/files/{file_id}",
        json={"path": "Notes/Alpha.md"},
        headers=_auth(tok),
    )
    assert renamed.status_code == 200
    assert renamed.json()["path"] == "Notes/Alpha.md"

    gone = test_client.post(
        f"/api/v1/files/{file_id}/append",
        params={"path": "Gone.md"},
        content=b"x\n",
        headers=_auth(tok),
    )
    assert gone.status_code == 404

    appended = test_client.post(
        "/api/v1/files",
        params={"path": "Beta.md", "follows": file_id},
        content=b"Second\n",
        headers=_auth(tok),
    )
    assert appended.status_code == 201
    assert appended.json()["space_id"] == space_id
    assert "follows:" in appended.json()["content"]
    beta_id = appended.json()["id"]

    links = test_client.get(f"/api/v1/files/{file_id}/links", headers=_auth(tok))
    assert links.status_code == 200
    inverses = links.json()["inverse_relationships"]
    assert any(item["rel_type"] == "followed_by" and item["target_file_id"] == beta_id for item in inverses)

    search = test_client.get(
        "/api/v1/search",
        params={"q": "searchme"},
        headers=_auth(tok),
    )
    assert search.status_code == 200
    assert any(hit["file_id"] == file_id for hit in search.json())

    spy_read = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(spy))
    assert spy_read.status_code == 404

    deleted = test_client.delete(f"/api/v1/files/{file_id}", headers=_auth(tok))
    assert deleted.status_code == 204
    gone = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok))
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_import_zip_and_unauthenticated(test_client, test_db_session: AsyncSession):
    owner = await _user(test_db_session, "import@example.com", "importer")
    tok = _login(test_client, owner.email, "testpassword123")
    space_id = test_client.post(
        "/api/v1/spaces", json={"name": "Imported"}, headers=_auth(tok)
    ).json()["id"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "Alpha_1.md",
            "---\ntitle: Alpha\ncategories:\n  - Work\nstatus: PUBLISHED\n---\nBody\n",
        )
    r = test_client.post(
        f"/api/v1/spaces/{space_id}/import",
        files={"file": ("export.zip", buf.getvalue(), "application/zip")},
        headers=_auth(tok),
    )
    assert r.status_code == 200
    assert r.json()["imported"] == 1
    listed = test_client.get("/api/v1/files", params={"space_id": space_id}, headers=_auth(tok))
    assert listed.json()[0]["path"] == "Alpha.md"

    anon = test_client.get("/api/v1/spaces")
    assert anon.status_code == 401


@pytest.mark.asyncio
async def test_files_list_filters_pin_and_cross_space_search(
    test_client, test_db_session: AsyncSession
):
    owner = await _user(test_db_session, "filters@example.com", "filters")
    tok = _login(test_client, owner.email, "testpassword123")
    space_a = test_client.post(
        "/api/v1/spaces", json={"name": "A"}, headers=_auth(tok)
    ).json()["id"]
    space_b = test_client.post(
        "/api/v1/spaces", json={"name": "B"}, headers=_auth(tok)
    ).json()["id"]
    a = test_client.post(
        "/api/v1/files",
        params={"path": "A.md", "space_id": space_a},
        content=b"---\ntags:\n  - project\n---\nsharedword\n",
        headers=_auth(tok),
    ).json()
    b = test_client.post(
        "/api/v1/files",
        params={"path": "B.md", "space_id": space_b},
        content=b"---\ntags:\n  - project/flit\n---\nsharedword\n",
        headers=_auth(tok),
    ).json()

    all_files = test_client.get("/api/v1/files", headers=_auth(tok)).json()
    assert {row["id"] for row in all_files} == {a["id"], b["id"]}
    assert all("space_id" in row for row in all_files)

    tagged = test_client.get("/api/v1/files", params={"tag": "project"}, headers=_auth(tok)).json()
    assert {row["id"] for row in tagged} == {a["id"], b["id"]}
    only_b = test_client.get(
        "/api/v1/files", params={"space_id": space_b}, headers=_auth(tok)
    ).json()
    assert [row["id"] for row in only_b] == [b["id"]]

    before = test_client.get(f"/api/v1/files/{a['id']}", headers=_auth(tok)).json()
    pinned = test_client.patch(
        f"/api/v1/files/{a['id']}", json={"pinned": True}, headers=_auth(tok)
    )
    assert pinned.status_code == 200
    assert pinned.json()["pinned"] is True
    assert pinned.json()["content"] == before["content"]
    assert pinned.json()["content_sha256"] == before["content_sha256"]
    pinned_list = test_client.get(
        "/api/v1/files", params={"pinned": True}, headers=_auth(tok)
    ).json()
    assert [row["id"] for row in pinned_list] == [a["id"]]

    hits = test_client.get("/api/v1/search", params={"q": "sharedword"}, headers=_auth(tok)).json()
    assert {hit["file_id"] for hit in hits} == {a["id"], b["id"]}
    assert {tuple(hit["tags"]) for hit in hits} == {("project",), ("project/flit",)}
    scoped = test_client.get(
        "/api/v1/search",
        params={"q": "sharedword", "space_id": space_a},
        headers=_auth(tok),
    ).json()
    assert [hit["file_id"] for hit in scoped] == [a["id"]]
    assert scoped[0]["space_name"] == "A"
    tagged = test_client.get(
        "/api/v1/search",
        params={"q": "sharedword", "tag": "project"},
        headers=_auth(tok),
    ).json()
    assert {hit["file_id"] for hit in tagged} == {a["id"], b["id"]}
    nested = test_client.get(
        "/api/v1/search",
        params={"q": "sharedword", "tag": "project/flit"},
        headers=_auth(tok),
    ).json()
    assert [hit["file_id"] for hit in nested] == [b["id"]]


@pytest.mark.asyncio
async def test_create_uses_default_space_and_autocreates_notes(
    test_client, test_db_session: AsyncSession
):
    owner = await _user(test_db_session, "default@example.com", "defaultspace")
    tok = _login(test_client, owner.email, "testpassword123")

    created = test_client.post(
        "/api/v1/files",
        params={"path": "First.md"},
        content=b"hello\n",
        headers=_auth(tok),
    )
    assert created.status_code == 201
    spaces = test_client.get("/api/v1/spaces", headers=_auth(tok)).json()
    assert len(spaces) == 1
    assert spaces[0]["name"] == "Notes"
    assert created.json()["space_id"] == spaces[0]["id"]

    older = test_client.post(
        "/api/v1/spaces", json={"name": "Later"}, headers=_auth(tok)
    ).json()["id"]
    again = test_client.post(
        "/api/v1/files",
        params={"path": "Second.md"},
        content=b"again\n",
        headers=_auth(tok),
    )
    assert again.status_code == 201
    assert again.json()["space_id"] == spaces[0]["id"]
    assert again.json()["space_id"] != older

    gone = test_client.post(
        f"/api/v1/spaces/{spaces[0]['id']}/files",
        params={"path": "Old.md"},
        content=b"x\n",
        headers=_auth(tok),
    )
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_color_and_tag_manager(test_client, test_db_session: AsyncSession):
    owner = await _user(test_db_session, "tags@example.com", "tagowner")
    other = await _user(test_db_session, "notags@example.com", "notags")
    tok = _login(test_client, owner.email, "testpassword123")
    spy = _login(test_client, other.email, "testpassword123")
    created = test_client.post(
        "/api/v1/files",
        params={"path": "Tagged.md"},
        content=b"---\ntitle: Keep\ntags:\n  - project/flit\n  - inbox\n---\nBody stays\n",
        headers=_auth(tok),
    )
    assert created.status_code == 201
    file_id = created.json()["id"]
    before = created.json()["content"]

    colored = test_client.patch(
        f"/api/v1/files/{file_id}", json={"color": 120}, headers=_auth(tok)
    )
    assert colored.status_code == 200
    assert colored.json()["color"] == 120
    assert colored.json()["content"] == before
    listed = test_client.get("/api/v1/files", headers=_auth(tok)).json()
    assert listed[0]["color"] == 120
    cleared = test_client.patch(
        f"/api/v1/files/{file_id}", json={"color": None}, headers=_auth(tok)
    )
    assert cleared.json()["color"] is None
    assert cleared.json()["content"] == before

    tags = test_client.get("/api/v1/tags", headers=_auth(tok)).json()
    assert {row["tag"]: row["count"] for row in tags} == {"inbox": 1, "project/flit": 1}
    assert test_client.get("/api/v1/tags", headers=_auth(spy)).json() == []

    renamed = test_client.patch(
        "/api/v1/tags/project/flit",
        json={"name": "work/flit"},
        headers=_auth(tok),
    )
    assert renamed.status_code == 200
    assert renamed.json() == {"tag": "work/flit", "count": 1}
    body = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()
    assert "work/flit" in body["content"]
    assert "project/flit" not in body["content"]
    assert "title: Keep" in body["content"]
    assert "Body stays" in body["content"]

    merged = test_client.patch(
        "/api/v1/tags/inbox", json={"name": "work/flit"}, headers=_auth(tok)
    )
    assert merged.json()["count"] == 1
    body = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()["content"]
    assert body.count("work/flit") == 1

    deleted = test_client.delete("/api/v1/tags/work/flit", headers=_auth(tok))
    assert deleted.status_code == 204
    assert test_client.get("/api/v1/tags", headers=_auth(tok)).json() == []
    body = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()["content"]
    assert "work/flit" not in body
    assert "Body stays" in body


@pytest.mark.asyncio
async def test_inline_tag_rename_delete_and_index(
    test_client, test_db_session: AsyncSession
):
    owner = await _user(test_db_session, "inline@example.com", "inline")
    tok = _login(test_client, owner.email, "testpassword123")
    created = test_client.post(
        "/api/v1/files",
        params={"path": "Inline.md"},
        content=(
            b"Body #project and #project/flit.\n"
            b"# Heading #project\n"
            b"```\n#project\n```\n"
            b"Inline `#project`.\n"
            b"Url https://example.com/#project\n"
        ),
        headers=_auth(tok),
    )
    assert created.status_code == 201
    file_id = created.json()["id"]
    tags = {row["tag"]: row["count"] for row in test_client.get("/api/v1/tags", headers=_auth(tok)).json()}
    assert tags == {"project": 1, "project/flit": 1}

    before = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()
    renamed = test_client.patch(
        "/api/v1/tags/project", json={"name": "work"}, headers=_auth(tok)
    )
    assert renamed.status_code == 200
    after = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()
    assert after["rev"] == before["rev"] + 1
    assert "Body #work and #work/flit." in after["content"]
    assert "# Heading #project" in after["content"]
    assert "```\n#project\n```" in after["content"]
    assert "Inline `#project`." in after["content"]
    assert "https://example.com/#project" in after["content"]
    tags = {row["tag"]: row["count"] for row in test_client.get("/api/v1/tags", headers=_auth(tok)).json()}
    assert tags == {"work": 1, "work/flit": 1}

    deleted = test_client.delete("/api/v1/tags/work", headers=_auth(tok))
    assert deleted.status_code == 204
    body = test_client.get(f"/api/v1/files/{file_id}", headers=_auth(tok)).json()["content"]
    assert "Body work and #work/flit." in body
    tags = {row["tag"]: row["count"] for row in test_client.get("/api/v1/tags", headers=_auth(tok)).json()}
    assert tags == {"work/flit": 1}


@pytest.mark.asyncio
async def test_space_export_zip_owner_only(test_client, test_db_session: AsyncSession):
    owner = await _user(test_db_session, "export@example.com", "exporter")
    other = await _user(test_db_session, "noexport@example.com", "noexport")
    tok = _login(test_client, owner.email, "testpassword123")
    spy = _login(test_client, other.email, "testpassword123")
    space_id = test_client.post(
        "/api/v1/spaces", json={"name": "Vault"}, headers=_auth(tok)
    ).json()["id"]
    raw_a = b"---\r\ntitle: A\r\n---\r\nBody A\r\n"
    raw_b = "\ufeff---\ntitle: B\n---\nBody B\n".encode("utf-8")
    test_client.post(
        "/api/v1/files",
        params={"path": "Notes/A.md", "space_id": space_id},
        content=raw_a,
        headers=_auth(tok),
    )
    test_client.post(
        "/api/v1/files",
        params={"path": "B.md", "space_id": space_id},
        content=raw_b,
        headers=_auth(tok),
    )

    exported = test_client.get(f"/api/v1/spaces/{space_id}/export", headers=_auth(tok))
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/zip")
    assert "Vault.zip" in exported.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        assert set(zf.namelist()) == {"Notes/A.md", "B.md"}
        assert zf.read("Notes/A.md") == raw_a
        assert zf.read("B.md") == raw_b

    stolen = test_client.get(f"/api/v1/spaces/{space_id}/export", headers=_auth(spy))
    assert stolen.status_code == 404


@pytest.mark.asyncio
async def test_file_list_tags_and_pinned_recent_order(
    test_client, test_db_session: AsyncSession
):
    owner = await _user(test_db_session, "order@example.com", "orderer")
    tok = _login(test_client, owner.email, "testpassword123")
    older = test_client.post(
        "/api/v1/files",
        params={"path": "Older.md"},
        content=b"---\ntags: [inbox]\n---\nolder\n",
        headers=_auth(tok),
    ).json()
    newer = test_client.post(
        "/api/v1/files",
        params={"path": "Newer.md"},
        content=b"---\ntags: [work]\n---\nnewer #work\n",
        headers=_auth(tok),
    ).json()
    pinned = test_client.patch(
        f"/api/v1/files/{older['id']}", json={"pinned": True}, headers=_auth(tok)
    ).json()
    listed = test_client.get("/api/v1/files", headers=_auth(tok)).json()
    assert [row["id"] for row in listed] == [older["id"], newer["id"]]
    assert listed[0]["pinned"] is True
    assert listed[0]["tags"] == ["inbox"]
    assert listed[1]["tags"] == ["work"]
    assert pinned["tags"] == ["inbox"]
    assert pinned["updated_at"]
