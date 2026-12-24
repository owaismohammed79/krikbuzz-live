"""Moderated fan chat endpoints."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db import get_db
from app.models import ChatMessage, Match, User
from app.services.ai import ai_service
from app.services.pubsub import pubsub_manager
from app.services.ratelimit import CHAT_LIMIT, CHAT_WINDOW_SECONDS, check_chat_rate_limit

router = APIRouter(prefix="/api/matches", tags=["chat"])

RATE_LIMIT_DETAIL = (
    f"Rate limit exceeded: max {CHAT_LIMIT} messages per {int(CHAT_WINDOW_SECONDS)} seconds"
)


class ChatRequest(BaseModel):
    text: str


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _message_out(message: ChatMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "match_id": message.match_id,
        "user_id": message.user_id,
        "user_name": message.user_name,
        "text": message.text,
        "created_at": _iso_utc(message.created_at),
    }


@router.post("/{match_id}/chat")
async def post_chat(
    match_id: str,
    body: ChatRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    text = (body.text or "").strip()
    if not text or len(text) > 500:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Chat text must be between 1 and 500 characters",
        )

    # Enforce the per-user sliding window BEFORE moderation or persistence, so a
    # rejected message can never be stored or broadcast.
    allowed, retry_after = await check_chat_rate_limit(match_id, user.id)
    if not allowed:
        retry_header = str(max(1, math.ceil(retry_after)))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=RATE_LIMIT_DETAIL,
            headers={"Retry-After": retry_header},
        )

    allowed_by_moderation, reason = await ai_service.moderate_chat_text(text)
    if not allowed_by_moderation:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=reason or "Message blocked by moderation",
        )

    message = ChatMessage(
        match_id=match.id,
        user_id=user.id,
        user_name=user.name,
        text=text,
    )
    db.add(message)
    await db.commit()
    await db.refresh(message)

    payload = _message_out(message)
    await pubsub_manager.publish_event(
        match.id,
        {"type": "chat", "matchId": match.id, **payload},
    )
    return {"message": payload}


@router.get("/{match_id}/chat")
async def list_chat(
    match_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.match_id == match_id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(50)
    )
    rows = list(reversed(result.scalars().all()))
    return {"messages": [_message_out(row) for row in rows]}
