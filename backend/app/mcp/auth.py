"""Bearer authentication for the remote MCP transport.

Every HTTP request to `/mcp` (initialize, tool call, stream, delete) must carry
a valid Twiggy access token. The transport middleware rejects missing/invalid
tokens with 401 before any MCP handling; tool handlers independently re-resolve
the same Authorization header against the database so identity never comes from
model/tool arguments.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from ..db import SessionLocal
from ..security import resolve_access_token


def _bearer_from_headers(headers: dict[str, str]) -> str | None:
    header = headers.get("authorization") or ""
    parts = header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


def verify_bearer_token(token: str) -> str | None:
    """Return the authenticated user id for a valid token, else None."""
    db = SessionLocal()
    try:
        resolved = resolve_access_token(db, token)
        return resolved[0].id if resolved else None
    finally:
        db.close()


class McpSessionHolder:
    """Holds the session manager created for the current app lifespan.

    A fresh StreamableHTTPSessionManager is created on each app startup because
    the SDK manager is single-use; this keeps TestClient/uvicorn restarts safe.
    """

    def __init__(self) -> None:
        self.manager: StreamableHTTPSessionManager | None = None


class McpHttpApp:
    """ASGI bridge that forwards `/mcp` requests to the current session manager."""

    def __init__(self, holder: McpSessionHolder) -> None:
        self.holder = holder

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        manager = self.holder.manager
        if manager is None:
            body = json.dumps(
                {
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": "MCP server is not ready.",
                    }
                }
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await manager.handle_request(scope, receive, send)


async def _send_unauthorized(send: Any, message: str) -> None:
    body = json.dumps(
        {
            "error": {
                "code": "UNAUTHENTICATED",
                "message": message,
            }
        }
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b'Bearer realm="mcp"'),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class McpBearerAuthMiddleware:
    """ASGI middleware requiring a valid Twiggy bearer token on every request."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        raw_headers = scope.get("headers") or []
        headers: dict[str, str] = {}
        for key, value in raw_headers:
            try:
                headers[key.decode("latin-1").lower()] = value.decode("latin-1")
            except (AttributeError, TypeError, UnicodeDecodeError):
                # Skip malformed ASGI header entries without breaking auth parsing.
                headers.setdefault("", "")
        token = _bearer_from_headers(headers)
        if not token:
            await _send_unauthorized(send, "Missing or invalid bearer token.")
            return
        user_id = verify_bearer_token(token)
        if not user_id:
            await _send_unauthorized(send, "Invalid or expired bearer token.")
            return
        await self.app(scope, receive, send)
