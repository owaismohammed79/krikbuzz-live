from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_admin
from app.db import get_db
from app.models import Ball, Game, Match, User
from app.schemas import SimulateDelivery
from app.services.cricket_engine import (
    compute_prediction_window,
    compute_scoreboard,
    serialize_ball,
)
from app.services.match_ops import load_game_balls, record_delivery

router = APIRouter(prefix="/api/matches", tags=["matches"])


async def _snapshot_for_match(db: AsyncSession, match: Match) -> dict[str, Any]:
    game = await db.get(Game, match.current_game_id) if match.current_game_id else None
    balls = await load_game_balls(db, game.id) if game is not None else []
    innings = int(game.current_innings) if game is not None else 1
    game_id = game.id if game is not None else None
    game_status = game.status if game is not None else "live"
    innings1_total = sum((b.runs_off_bat or 0) + (b.extras or 0) for b in balls if b.innings == 1)
    scoreboard = compute_scoreboard(
        balls,
        innings,
        match.team_a,
        match.team_b,
        match.overs_limit,
        game_id,
        match.last_seq,
        innings1_total=innings1_total if innings == 2 else None,
    )
    prediction_window = compute_prediction_window(
        balls,
        game_id,
        innings,
        match.overs_limit,
        game_status,
    )
    return {
        "id": match.id,
        "title": match.title,
        "team_a": match.team_a,
        "team_b": match.team_b,
        "status": match.status,
        "overs_limit": match.overs_limit,
        "game_id": game_id,
        "last_seq": match.last_seq,
        "scoreboard": scoreboard,
        "prediction_window": prediction_window,
        "result_text": game.result_text if game is not None else None,
    }


@router.get("")
async def list_matches(db: AsyncSession = Depends(get_db)) -> dict:
    result = await db.execute(select(Match).order_by(Match.created_at.asc()))
    matches = []
    for match in result.scalars().all():
        matches.append(await _snapshot_for_match(db, match))
    return {"matches": matches}


@router.get("/{match_id}/balls")
async def list_balls(
    match_id: str,
    since: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    result = await db.execute(
        select(Ball)
        .where(Ball.match_id == match_id, Ball.seq > since)
        .order_by(Ball.seq.asc())
    )
    balls = [serialize_ball(ball) for ball in result.scalars().all()]
    snapshot = await _snapshot_for_match(db, match)
    return {
        "balls": balls,
        "last_seq": match.last_seq,
        "scoreboard": snapshot["scoreboard"],
    }


@router.post("/{match_id}/simulate")
async def simulate_ball(
    match_id: str,
    body: Optional[SimulateDelivery] = Body(default=None),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    match = await db.get(Match, match_id)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    override = body.model_dump(exclude_none=True) if body is not None else None
    try:
        return await record_delivery(db, match_id, override or None)
    except LookupError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")
