"""Unmatched GET/HEAD paths on core redirect to the web app."""

import anyio

from main import app
from public_url import web_redirect_url


def test_unmatched_get_redirects_with_path_and_query(test_client):
    response = test_client.get("/notes?folder=inbox&x=1", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == "https://flit-pkm.com/notes?folder=inbox&x=1"


def test_unmatched_api_get_stays_404(test_client):
    response = test_client.get("/api/does-not-exist", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"] == "Not Found"


def test_unmatched_post_stays_404(test_client):
    response = test_client.post("/notes", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"] == "Not Found"


def test_protocol_relative_path_stays_on_web_origin():
    location = web_redirect_url("//evil.com/phish", "x=1")
    assert location == "https://flit-pkm.com//evil.com/phish?x=1"
    assert location.startswith("https://flit-pkm.com/")
    assert not location.startswith("//")

    messages: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    async def call():
        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "//evil.com/phish",
                "raw_path": b"//evil.com/phish",
                "query_string": b"x=1",
                "headers": [(b"host", b"testserver")],
                "client": ("127.0.0.1", 123),
                "server": ("testserver", 80),
                "root_path": "",
            },
            receive,
            send,
        )

    anyio.run(call)
    start = next(m for m in messages if m["type"] == "http.response.start")
    headers = {k.decode(): v.decode() for k, v in start["headers"]}
    redirected = headers["location"]
    assert start["status"] == 301
    assert redirected == "https://flit-pkm.com//evil.com/phish?x=1"
    assert redirected.startswith("https://flit-pkm.com/")
    assert not redirected.startswith("//")
