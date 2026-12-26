"""Conversation orchestrator for Genie chat and SSE streaming."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..errors import ApiError
from ..models import ConversationMessage, ConversationSession, ToolEvent, User
from .llm_provider import run_agent_turn
from .mcp_client import open_mcp_runner

logger = logging.getLogger(__name__)


def get_or_create_session(
    db: Session, *, user: User, session_id: str | None = None
) -> ConversationSession:
    if session_id:
        session = db.get(ConversationSession, session_id)
        if not session or session.user_id != user.id:
            raise ApiError(404, "NOT_FOUND", "Conversation session not found.")
        return session

    session = ConversationSession(user_id=user.id)
    db.add(session)
    db.flush()
    return session


def load_session_history(
    db: Session, *, session_id: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.session_id == session_id)
        .order_by(ConversationMessage.created_at.asc())
    ).all()
    history: list[dict[str, Any]] = []
    latest_state: dict[str, Any] = {}
    for row in rows:
        content = row.content or {}
        if "text" in content:
            history.append({"role": row.role, "text": content["text"]})
        if isinstance(content.get("state"), dict):
            latest_state = dict(content["state"])
    return history, latest_state


def format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def stream_chat_events(
    *,
    user_id: str,
    bearer_token: str,
    message: str,
    session_id: str | None,
    asgi_app: Any,
) -> AsyncIterator[str]:
    """Run one Genie turn over MCP and yield SSE frames."""
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if not user:
            yield format_sse(
                "error", {"code": "UNAUTHENTICATED", "message": "User not found."}
            )
            return

        try:
            session = get_or_create_session(db, user=user, session_id=session_id)
        except ApiError as exc:
            yield format_sse("error", {"code": exc.code, "message": exc.message})
            return

        history, latest_state = load_session_history(db, session_id=session.id)
        user_msg = ConversationMessage(
            session_id=session.id,
            role="user",
            content={"text": message},
        )
        db.add(user_msg)
        db.commit()
        resolved_session_id = session.id
        db.refresh(user)
    finally:
        db.close()

    yield format_sse("session", {"session_id": resolved_session_id})

    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def emit(event: str, payload: dict[str, Any]) -> None:
        await queue.put((event, payload))

    async def worker() -> None:
        try:
            db_inner = SessionLocal()
            try:
                user_inner = db_inner.get(User, user_id)
                if user_inner is None:
                    raise RuntimeError("Authenticated user no longer exists.")
                timeout_s = max(1, get_settings().chat_turn_timeout_seconds)

                async def _execute_turn():
                    async with open_mcp_runner(
                        bearer_token=bearer_token,
                        asgi_app=asgi_app,
                        on_event=emit,
                    ) as runner:
                        turn_out = await run_agent_turn(
                            message=message,
                            user=user_inner,
                            runner=runner,
                            history=history,
                            session_state=latest_state,
                            emit=emit,
                            db=db_inner,
                        )
                        return turn_out, runner.events

                turn_out, recorded_events = await asyncio.wait_for(
                    _execute_turn(), timeout=timeout_s
                )

                # Persist tool events & assistant message.
                for ev in recorded_events:
                    db_inner.add(
                        ToolEvent(
                            session_id=resolved_session_id,
                            tool_name=ev.tool_name,
                            purpose=ev.purpose,
                            status=ev.status,
                            duration_ms=ev.duration_ms,
                            error_code=ev.error_code,
                        )
                    )
                db_inner.add(
                    ConversationMessage(
                        session_id=resolved_session_id,
                        role="assistant",
                        content={
                            "text": turn_out.reply,
                            "state": turn_out.state,
                        },
                    )
                )
                db_inner.commit()

                # Stream assistant text in chunks.
                reply = turn_out.reply
                chunk_size = 48
                for i in range(0, len(reply), chunk_size):
                    await emit("message_delta", {"delta": reply[i : i + chunk_size]})
                await emit(
                    "done",
                    {
                        "session_id": resolved_session_id,
                        "message": reply,
                        "cart": turn_out.cart,
                        "preview": turn_out.preview,
                        "order": turn_out.order,
                        "restaurants": turn_out.restaurants,
                        "menu": turn_out.menu,
                    },
                )
            finally:
                db_inner.close()
        except asyncio.TimeoutError:
            logger.warning("Chat turn timed out for session %s", resolved_session_id)
            await emit(
                "error",
                {
                    "code": "TIMEOUT_ERROR",
                    "message": "The assistant request timed out. Please try again.",
                },
            )
        except asyncio.CancelledError:
            logger.info("Chat turn cancelled for session %s", resolved_session_id)
            raise
        except Exception:
            logger.exception("Unhandled error in chat stream for session %s", resolved_session_id)
            await emit(
                "error",
                {"code": "INTERNAL_ERROR", "message": "An unexpected error occurred."},
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            ev_name, payload = item
            yield format_sse(ev_name, payload)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
