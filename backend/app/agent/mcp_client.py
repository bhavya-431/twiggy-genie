"""MCP client wrapper for the Genie agent.

Connects to the `/mcp` Streamable HTTP endpoint using the official MCP Python
SDK (`ClientSession` + `streamable_http_client`) with the user's verified
bearer token, so Genie uses the exact same tools, auth, and backend rules as
external MCP clients.
"""

from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@dataclass
class RecordedToolEvent:
    tool_name: str
    purpose: str
    status: str  # "ok" | "error"
    duration_ms: int
    error_code: str | None = None


@dataclass
class McpCallResult:
    ok: bool
    data: Any = None
    error: dict[str, Any] | None = None
    duration_ms: int = 0


ToolEventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def _parse_tool_error(text: str) -> dict[str, Any]:
    start = text.find("{")
    if start >= 0:
        try:
            parsed = json.loads(text[start:])
            if isinstance(parsed, dict) and "error" in parsed:
                return parsed["error"]
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"code": "TOOL_ERROR", "message": text or "Tool call failed."}


class McpToolRunner:
    """Runs MCP tool calls for a single authenticated user session."""

    def __init__(
        self,
        *,
        session: ClientSession,
        on_event: ToolEventCallback | None = None,
    ) -> None:
        self._session = session
        self._on_event = on_event
        self.events: list[RecordedToolEvent] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._session.list_tools()
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.inputSchema or {"type": "object", "properties": {}},
                },
            }
            for tool in result.tools
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        purpose: str = "",
    ) -> McpCallResult:
        args = arguments or {}
        if self._on_event is not None:
            await self._on_event(
                "tool_start",
                {"tool_name": name, "purpose": purpose or f"Call {name}"},
            )
        t0 = time.perf_counter()
        try:
            result = await self._session.call_tool(name, args)
            duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
            if result.is_error:
                raw_text = ""
                if result.content:
                    raw_text = getattr(result.content[0], "text", "") or ""
                err = _parse_tool_error(raw_text)
                err_code = str(err.get("code") or "TOOL_ERROR")
                ev = RecordedToolEvent(
                    tool_name=name,
                    purpose=purpose or f"Call {name}",
                    status="error",
                    duration_ms=duration_ms,
                    error_code=err_code,
                )
                self.events.append(ev)
                if self._on_event is not None:
                    await self._on_event(
                        "tool_result",
                        {
                            "tool_name": name,
                            "purpose": ev.purpose,
                            "status": "error",
                            "duration_ms": duration_ms,
                            "error_code": err_code,
                            "message": err.get("message", ""),
                        },
                    )
                return McpCallResult(ok=False, error=err, duration_ms=duration_ms)

            data = result.structured_content
            if data is None and result.content:
                raw_text = getattr(result.content[0], "text", "") or ""
                if raw_text:
                    try:
                        data = json.loads(raw_text)
                    except json.JSONDecodeError:
                        data = {"text": raw_text}

            ev = RecordedToolEvent(
                tool_name=name,
                purpose=purpose or f"Call {name}",
                status="ok",
                duration_ms=duration_ms,
            )
            self.events.append(ev)
            if self._on_event is not None:
                await self._on_event(
                    "tool_result",
                    {
                        "tool_name": name,
                        "purpose": ev.purpose,
                        "status": "ok",
                        "duration_ms": duration_ms,
                        "error_code": None,
                    },
                )
            return McpCallResult(ok=True, data=data, duration_ms=duration_ms)
        except Exception as exc:
            duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
            ev = RecordedToolEvent(
                tool_name=name,
                purpose=purpose or f"Call {name}",
                status="error",
                duration_ms=duration_ms,
                error_code="MCP_TRANSPORT_ERROR",
            )
            self.events.append(ev)
            if self._on_event is not None:
                await self._on_event(
                    "tool_result",
                    {
                        "tool_name": name,
                        "purpose": ev.purpose,
                        "status": "error",
                        "duration_ms": duration_ms,
                        "error_code": "MCP_TRANSPORT_ERROR",
                    },
                )
            return McpCallResult(
                ok=False,
                error={"code": "MCP_TRANSPORT_ERROR", "message": str(exc)},
                duration_ms=duration_ms,
            )


@asynccontextmanager
async def open_mcp_runner(
    *,
    bearer_token: str,
    asgi_app: Any = None,
    mcp_url: str = "http://testserver/mcp",
    on_event: ToolEventCallback | None = None,
):
    """Open an authenticated MCP ClientSession over Streamable HTTP."""
    headers = {"Authorization": f"Bearer {bearer_token}"}
    if asgi_app is not None:
        http_client = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=asgi_app),
            base_url="http://testserver",
            headers=headers,
            timeout=30.0,
        )
        target_url = "http://testserver/mcp"
    else:
        http_client = httpx2.AsyncClient(headers=headers, timeout=30.0)
        target_url = mcp_url

    async with http_client:
        async with streamable_http_client(
            target_url,
            http_client=http_client,
            terminate_on_close=(asgi_app is None),
        ) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield McpToolRunner(session=session, on_event=on_event)
