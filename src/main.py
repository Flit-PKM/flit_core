import json
import logging

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
import uvicorn

from routes.admin import router as admin_router
from routes.admin_webhook import router as admin_webhook_router
from routes.access_code import router as access_code_router
from routes.user import router as user_router, current_user_router
from routes.auth import router as auth_router
from routes.oauth import router as oauth_router
from routes.connected_app import router as connected_app_router
from routes.connect import router as connect_router
from routes.app import router as app_router
from routes.subscription import router as subscription_router
from routes.feedback import router as feedback_router
from routes.verify import router as verify_router
from routes.password_reset import router as password_reset_router
from routes.billing import router as billing_router
from routes.space import router as space_router
from flit_mcp.openapi import augment_mcp_openapi
from openapi_augment import augment_core_openapi
from flit_mcp.setup import register_mcp, register_mcp_openapi
from middleware.cors import McpReflectOriginMiddleware
from middleware.logging import RequestLoggingMiddleware, log_exceptions_middleware
from logging_config import setup_logging
from limiter import limiter
from sqlalchemy import text

from config import settings
from database.engine import engine
from public_url import web_redirect_url
from exceptions import (
    BaseAppException,
    NotFoundError,
    ValidationError,
    AuthenticationError,
    AuthorizationError,
    PaymentRequiredError,
    ConflictError,
    BusinessLogicError,
)

# Setup logging
setup_logging()
logger = logging.getLogger(__name__)


def _format_for_log(obj: object) -> str:
    """Format a Python object for human-readable log output (indented)."""
    if obj is None:
        return "null"
    if isinstance(obj, bytes):
        try:
            return json.dumps(json.loads(obj.decode("utf-8")), indent=2, default=str)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return repr(obj)
    if isinstance(obj, (dict, list)):
        return json.dumps(obj, indent=2, default=str)
    return str(obj)


logger.info("FastAPI application starting up")

app = FastAPI(
    title="Flit Core",
    description="Flit PKM backend",
    version="0.1.0",
)


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    augment_core_openapi(schema, app)
    augment_mcp_openapi(schema, app)
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Unmatched browser paths used to be served by the web app on this host.
# Keep API/MCP/OAuth/docs/health 404s; send other GET/HEAD misses to WEB_ORIGIN.
_WEB_REDIRECT_SKIP_PREFIXES = (
    "/api",
    "/mcp",
    "/.well-known",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/health",
)


def _skip_web_redirect(path: str) -> bool:
    return any(
        path == prefix or path.startswith(prefix + "/")
        for prefix in _WEB_REDIRECT_SKIP_PREFIXES
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_or_web_redirect(request: Request, exc: StarletteHTTPException):
    if (
        exc.status_code == status.HTTP_404_NOT_FOUND
        and request.method in {"GET", "HEAD"}
        and not _skip_web_redirect(request.url.path)
    ):
        return RedirectResponse(
            url=web_redirect_url(request.url.path, request.url.query),
            status_code=status.HTTP_301_MOVED_PERMANENTLY,
        )
    return await http_exception_handler(request, exc)


@app.get("/api/health", tags=["health"])
async def health():
    """Readiness/liveness: returns 200 and optionally checks DB connectivity."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as e:
        logger.warning("Health check DB probe failed: %s", e)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unhealthy", "detail": "database unreachable"},
        )
    return {"status": "ok"}


# Exception handlers: custom app exceptions via mapping; validation and base stay explicit
_APP_EXCEPTION_HANDLERS: dict[type[BaseAppException], tuple[int, dict[str, str] | None]] = {
    NotFoundError: (status.HTTP_404_NOT_FOUND, None),
    ValidationError: (status.HTTP_400_BAD_REQUEST, None),
    AuthenticationError: (status.HTTP_401_UNAUTHORIZED, {"WWW-Authenticate": "Bearer"}),
    AuthorizationError: (status.HTTP_403_FORBIDDEN, None),
    PaymentRequiredError: (status.HTTP_402_PAYMENT_REQUIRED, None),
    ConflictError: (status.HTTP_409_CONFLICT, None),
    BusinessLogicError: (status.HTTP_400_BAD_REQUEST, None),
}


async def _app_exception_handler(request: Request, exc: BaseAppException) -> JSONResponse:
    """Handle custom app exceptions using status and optional headers from mapping."""
    status_code, headers = _APP_EXCEPTION_HANDLERS.get(
        type(exc), (status.HTTP_500_INTERNAL_SERVER_ERROR, None)
    )
    detail = exc.detail
    if status_code == status.HTTP_500_INTERNAL_SERVER_ERROR and settings.ENVIRONMENT == "production":
        logger.exception("Unhandled BaseAppException (detail hidden in response)")
        detail = "Internal server error"
    if status_code >= 500:
        try:
            from service.admin_webhook import emit_error_unhandled_best_effort

            await emit_error_unhandled_best_effort(
                method=request.method,
                path=request.url.path,
                exception_type=type(exc).__name__,
                request_id=getattr(request.state, "request_id", None),
            )
        except Exception:
            logger.exception("Failed scheduling error.unhandled webhook")
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=headers,
    )


for exc_cls in _APP_EXCEPTION_HANDLERS:
    app.add_exception_handler(exc_cls, _app_exception_handler)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle FastAPI request validation errors (422)."""
    errors_formatted = _format_for_log(exc.errors())
    body_raw = getattr(exc, "body", None)
    body_formatted = _format_for_log(body_raw) if body_raw is not None else "N/A"
    logger.error(
        "Request validation error - Method: %s, Path: %s, Query: %s\n  Errors:\n%s\n  Body:\n%s",
        request.method,
        request.url.path,
        request.url.query or "(none)",
        "\n".join("    " + line for line in errors_formatted.splitlines()),
        "\n".join("    " + line for line in body_formatted.splitlines()),
    )
    content: dict = {"detail": jsonable_encoder(exc.errors())}
    if settings.ENVIRONMENT == "development" and hasattr(exc, "body"):
        content["body"] = jsonable_encoder(exc.body)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=content,
    )


@app.exception_handler(BaseAppException)
async def base_app_exception_handler(request: Request, exc: BaseAppException):
    """Handle any other BaseAppException exceptions (fallback when not in mapping)."""
    try:
        from service.admin_webhook import emit_error_unhandled_best_effort

        await emit_error_unhandled_best_effort(
            method=request.method,
            path=request.url.path,
            exception_type=type(exc).__name__,
            request_id=getattr(request.state, "request_id", None),
        )
    except Exception:
        logger.exception("Failed scheduling error.unhandled webhook")
    if settings.ENVIRONMENT == "production":
        logger.exception("BaseAppException (detail hidden in response)")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": exc.detail},
    )


# CORS: strict allowlist for /api; MCP routes reflect Origin (see middleware.cors).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(McpReflectOriginMiddleware)

app.add_middleware(SlowAPIMiddleware)
# Add middleware
app.middleware("http")(log_exceptions_middleware)
app.add_middleware(RequestLoggingMiddleware)


@app.middleware("http")
async def mcp_paid_access_middleware(request: Request, call_next):
    """Reject unpaid MCP protocol calls with 402 before JSON-RPC handling."""
    if request.url.path.rstrip("/") != "/mcp":
        return await call_next(request)
    from config import settings

    if not settings.MCP_ENABLED:
        return await call_next(request)
    from flit_mcp.router_setup import unpaid_mcp_response

    blocked = await unpaid_mcp_response(request)
    if blocked is not None:
        return blocked
    return await call_next(request)

app.include_router(auth_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(admin_webhook_router, prefix="/api")
app.include_router(access_code_router, prefix="/api")
app.include_router(current_user_router, prefix="/api")
app.include_router(user_router, prefix="/api")
app.include_router(oauth_router, prefix="/api")
app.include_router(connected_app_router, prefix="/api")
app.include_router(connect_router, prefix="/api")
app.include_router(app_router, prefix="/api")
app.include_router(space_router, prefix="/api")
app.include_router(subscription_router, prefix="/api")
app.include_router(feedback_router, prefix="/api")
app.include_router(verify_router, prefix="/api")
app.include_router(password_reset_router, prefix="/api")
app.include_router(billing_router, prefix="/api")

# MCP service (protocol, OAuth, API keys) — sibling to /api, not under it
register_mcp_openapi(app)
register_mcp(app)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
