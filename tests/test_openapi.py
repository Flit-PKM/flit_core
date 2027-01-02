"""OpenAPI schema documentation tests."""

from openapi_augment import API_TAG_DESCRIPTIONS
from main import app


def _fresh_schema() -> dict:
    app.openapi_schema = None
    return app.openapi()


def test_openapi_json_available(test_client):
    response = test_client.get("/openapi.json")
    assert response.status_code == 200
    assert "openapi" in response.json()


def test_openapi_description_includes_authentication():
    schema = _fresh_schema()
    desc = schema.get("info", {}).get("description", "")
    assert "Authentication" in desc
    assert "POST /api/auth/login-json" in desc
    assert "POST /api/auth/refresh" in desc


def test_api_tags_have_descriptions():
    schema = _fresh_schema()
    tag_map = {
        t["name"]: t.get("description", "")
        for t in schema.get("tags", [])
        if isinstance(t, dict) and t.get("name")
    }
    for name in API_TAG_DESCRIPTIONS:
        assert name in tag_map, f"Missing tag {name}"
        assert tag_map[name], f"Empty description for tag {name}"


def test_health_endpoint_tagged():
    schema = _fresh_schema()
    health = schema["paths"]["/api/health"]["get"]
    assert health.get("tags") == ["health"]


def test_space_routes_are_documented():
    schema = _fresh_schema()
    assert "/api/v1/spaces" in schema["paths"]
    assert "/api/v1/spaces/{space_id}/files" not in schema["paths"]
    assert "/api/v1/vaults" not in schema["paths"]
    assert "/api/v1/spaces/{space_id}/import" in schema["paths"]
    assert "/api/v1/spaces/{space_id}/export" in schema["paths"]
    assert "/api/v1/files" in schema["paths"]
    assert "post" in schema["paths"]["/api/v1/files"]
    assert "/api/v1/files/{file_id}" in schema["paths"]
    assert "/api/v1/files/{file_id}/append" not in schema["paths"]
    assert "/api/v1/search" in schema["paths"]
    assert "/api/v1/tags" in schema["paths"]
    assert "/api/notes" not in schema["paths"]
    assert "/api/sync/notes" not in schema["paths"]


def test_register_is_public():
    schema = _fresh_schema()
    op = schema["paths"]["/api/auth/register"]["post"]
    assert not op.get("security")


def test_root_is_not_the_web_app(test_client):
    response = test_client.get("/", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == "https://flit-pkm.com/"


def test_http_bearer_scheme_documented():
    schema = _fresh_schema()
    bearer = schema["components"]["securitySchemes"]["HTTPBearer"]
    assert bearer["scheme"] == "bearer"
    assert "JWT" in bearer["description"]
    assert "connect/exchange" in bearer["description"]
