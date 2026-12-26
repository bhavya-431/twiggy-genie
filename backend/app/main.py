from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import text
from starlette.routing import Route

from .config import get_settings
from .db import engine, init_db
from .errors import register_error_handlers
from .mcp.auth import McpBearerAuthMiddleware, McpHttpApp, McpSessionHolder
from .mcp.server import create_mcp_server
from .routers import auth, cart, catalogue, chat, eval_token, orders, profile


_INSECURE_JWT_SECRETS = {
    "dev-only-insecure-secret-change-me",
    "change-this-production-secret-before-deploying",
}


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.is_production and (
        settings.jwt_secret.strip() in _INSECURE_JWT_SECRETS
        or len(settings.jwt_secret.strip()) < 32
    ):
        raise RuntimeError(
            "JWT_SECRET must be set to a secure random value (>= 32 chars) in production."
        )

    mcp_server = create_mcp_server()
    mcp_holder = McpSessionHolder()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Build the Streamable HTTP session manager per app startup. The SDK
        # manager is single-use, which keeps multiple TestClient lifetimes and
        # real uvicorn restarts safe while sharing one registered tool set.
        mcp_http_app = mcp_server.streamable_http_app(
            streamable_http_path="/mcp",
            json_response=True,
            stateless_http=False,
            host="127.0.0.1",
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=False
            ),
        )
        mcp_holder.manager = mcp_server.session_manager
        async with mcp_http_app.router.lifespan_context(app):
            yield

    app = FastAPI(
        title="Twiggy Commerce API",
        version="0.1.0",
        description="Twiggy Genie commerce backend.",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid4().hex[:16]
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if not request.url.path.startswith(("/docs", "/redoc")):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
            )
        response.headers["X-Request-Id"] = request_id
        if request.url.path.startswith(("/api/auth/", "/api/profile", "/api/eval/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    register_error_handlers(app)
    init_db()

    @app.get("/", tags=["health"])
    def root() -> dict[str, str]:
        return {
            "service": "Twiggy Genie Commerce API",
            "status": "ok",
            "health": "/health",
            "docs": "/docs",
            "mcp": "/mcp",
        }

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["health"])
    def ready():
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "database": "unavailable"},
            )
        return {"status": "ready", "database": "ok"}

    app.include_router(auth.router)
    app.include_router(profile.router)
    app.include_router(eval_token.router)
    app.include_router(catalogue.router)
    app.include_router(cart.router)
    app.include_router(orders.router)
    app.include_router(chat.router)

    # Remote MCP server: exact path /mcp, Streamable HTTP, bearer auth on every
    # request. The route is ASGI-level so the SDK transport handles GET/POST/
    # DELETE per the MCP Streamable HTTP specification.
    app.router.routes.append(
        Route(
            "/mcp",
            endpoint=McpBearerAuthMiddleware(McpHttpApp(mcp_holder)),
            include_in_schema=False,
            name="mcp",
        )
    )
    return app


app = create_app()
