"""Genie chat SSE streaming and conversation history endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent.orchestrator import stream_chat_events
from ..db import get_db
from ..deps import extract_bearer, get_current_user, rate_limit
from ..errors import ApiError
from ..models import ConversationMessage, ConversationSession, ToolEvent, User
from ..schemas import (
    ChatRequest,
    ConversationListResponse,
    ConversationMessageOut,
    ConversationOut,
    ToolEventOut,
)

router = APIRouter(prefix="/api", tags=["chat"])


@router.post(
    "/chat/stream",
    dependencies=[Depends(rate_limit("chat"))],
)
async def chat_stream(
    payload: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
):
    token = extract_bearer(request)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid bearer token.")

    return StreamingResponse(
        stream_chat_events(
            user_id=user.id,
            bearer_token=token,
            message=payload.message,
            session_id=payload.session_id,
            asgi_app=request.app,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/conversations", response_model=ConversationListResponse)
def list_conversations(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationListResponse:
    sessions = db.scalars(
        select(ConversationSession)
        .where(ConversationSession.user_id == user.id)
        .order_by(ConversationSession.updated_at.desc())
    ).all()
    return ConversationListResponse(
        conversations=[
            {
                "id": s.id,
                "created_at": s.created_at,
                "updated_at": s.updated_at,
            }
            for s in sessions
        ]
    )


@router.get("/conversations/{session_id}", response_model=ConversationOut)
def get_conversation(
    session_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationOut:
    session = db.get(ConversationSession, session_id)
    if not session or session.user_id != user.id:
        raise ApiError(404, "NOT_FOUND", "Conversation session not found.")

    messages = db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.session_id == session.id)
        .order_by(ConversationMessage.created_at.asc())
    ).all()
    events = db.scalars(
        select(ToolEvent)
        .where(ToolEvent.session_id == session.id)
        .order_by(ToolEvent.created_at.asc())
    ).all()

    return ConversationOut(
        id=session.id,
        created_at=session.created_at,
        updated_at=session.updated_at,
        messages=[
            ConversationMessageOut(
                id=m.id,
                role=m.role,
                text=str((m.content or {}).get("text", "")),
                created_at=m.created_at,
            )
            for m in messages
        ],
        tool_events=[
            ToolEventOut(
                id=e.id,
                tool_name=e.tool_name,
                purpose=e.purpose,
                status=e.status,
                duration_ms=e.duration_ms,
                error_code=e.error_code,
                created_at=e.created_at,
            )
            for e in events
        ],
    )
