"""Prediction submission and public leaderboard endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db import get_db
from app.models import Ball, Game, Match, Prediction, User
from app.services.cricket_engine import compute_prediction_window
from app.services.predictions import get_leaderboard_entries

router = APIRouter(prefix="/api/matches", tags=["predictions"])


class PredictionRequest(BaseModel):
    innings: int = Field(..., ge=1)
    over: int = Field(..., ge=1)
    bucket: Literal["0-5", "6-10", "11+"]


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _prediction_out(prediction: Prediction) -> dict[str, Any]:
    return {
        "id": prediction.id,
        "match_id": prediction.match_id,
        "game_id": prediction.game_id,
        "user_id": prediction.user_id,
        "innings": prediction.innings,
        "over": prediction.over_num,
        "over_num": prediction.over_num,
        "bucket": prediction.bucket,
        "points_awarded": prediction.points_awarded,
        "created_at": _iso_utc(prediction.created_at),
    }


async def _lock_match(db: AsyncSession, match_id: str) -> Optional[Match]:
    conn = await db.connection()
    if conn.dialect.name == "sqlite":
        result = await db.execute(select(Match).where(Match.id == match_id))
        return result.scalar_one_or_none()
    await db.execute(
        text("SELECT * FROM matches WHERE id = :match_id FOR UPDATE"),
        {"match_id": match_id},
    )
    return await db.get(Match, match_id)


@router.post("/{match_id}/predictions")
async def submit_prediction(
    match_id: str,
    body: PredictionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await _lock_match(db, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    game = await db.get(Game, match.current_game_id) if match.current_game_id else None
    if game is None or game.status != "live":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No active game is open for predictions",
        )

    if body.innings < int(game.current_innings or 1):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Predictions are closed for this innings",
        )

    balls_result = await db.execute(
        select(Ball).where(Ball.game_id == game.id).order_by(Ball.seq.asc())
    )
    balls = list(balls_result.scalars().all())
    window = compute_prediction_window(
        balls,
        game.id,
        int(game.current_innings or 1),
        match.overs_limit,
        game.status,
    )
    if (
        not window.get("open")
        or int(window.get("innings") or 0) != body.innings
        or int(window.get("over") or 0) != body.over
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This over is not open for predictions",
        )

    started = await db.scalar(
        select(Ball.id).where(
            Ball.game_id == game.id,
            Ball.innings == body.innings,
            Ball.over_num >= body.over,
        )
    )
    if started is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Predictions are locked because this over has started",
        )
    prediction = Prediction(
        match_id=match.id,
        game_id=game.id,
        user_id=user.id,
        innings=body.innings,
        over_num=body.over,
        bucket=body.bucket,
        points_awarded=None,
    )
    db.add(prediction)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Prediction already submitted for this over",
        )
    await db.refresh(prediction)
    return {"prediction": _prediction_out(prediction)}


@router.get("/{match_id}/leaderboard")
async def match_leaderboard(
    match_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
    entries = await get_leaderboard_entries(db, match_id)
    return {"leaderboard": entries}
