"""Public site URL for email links, MCP issuer, redirects."""

from __future__ import annotations

from urllib.parse import urlparse

from config import settings
from exceptions import ValidationError


def web_origin() -> str:
    """Public origin of the Flit web app."""
    return (settings.WEB_ORIGIN or "https://flit-pkm.com").strip().rstrip("/")


def web_redirect_url(path: str, query: str = "") -> str:
    """Absolute web-app URL for a request path. Always stays on WEB_ORIGIN."""
    origin = web_origin()
    if not path.startswith("/"):
        path = "/" + path
    url = f"{origin}{path}"
    if query:
        url = f"{url}?{query}"
    parsed = urlparse(url)
    expected = urlparse(origin)
    if parsed.scheme != expected.scheme or parsed.netloc != expected.netloc:
        url = f"{origin}/"
        if query:
            url = f"{url}?{query}"
    return url


def public_base_url() -> str:
    """Public URL of this API (MCP OAuth issuer, email links, etc.)."""
    configured = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if configured:
        return configured
    if settings.ENVIRONMENT == "development":
        return "http://127.0.0.1:8000"
    if settings.ENVIRONMENT == "test":
        return "http://testserver"
    raise ValidationError(
        "PUBLIC_BASE_URL must be set when ENVIRONMENT is production"
    )
