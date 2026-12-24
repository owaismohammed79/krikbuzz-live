"""Ask the Match endpoint: grounded Q&A over verified match facts."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db, get_redis
from app.models import Match
from app.services.ai import ai_service

router = APIRouter(prefix="/api/matches", tags=["ask"])

MAX_QUESTION_CHARS = 500


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS)


@router.post("/{match_id}/ask")
async def ask_match(
    match_id: str,
    body: AskRequest,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Answer a question using only verified facts recorded for this match."""
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Question must be a non-empty string",
        )

    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    redis = await get_redis()
    answer = await ai_service.answer_match_question(db, redis, match_id, question)
    return {"answer": answer}
