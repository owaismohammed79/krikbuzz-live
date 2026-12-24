from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_admin
from app.db import get_db
from app.models import Ball, Game, Match, User
from app.schemas import SimulateDelivery
from app.services.cricket_engine import serialize_ball
from app.services.match_ops import match_view, record_delivery

router = APIRouter(prefix="/api/matches", tags=["matches"])


async def _snapshot_for_match(
    db: AsyncSession, match: Match, game: Game | None,
) -> tuple[dict[str, Any], list[Ball]]:
    # Match and Game came from one read. Ignore deliveries committed after it.
    result = await db.scalars(
        select(Ball)
        .where(Ball.game_id == match.current_game_id, Ball.seq <= match.last_seq)
        .order_by(Ball.seq)
    )
    balls = list(result)
    return {
        "id": match.id,
        "title": match.title,
        "team_a": match.team_a,
        "team_b": match.team_b,
        "status": match.status,
        "overs_limit": match.overs_limit,
        "game_id": match.current_game_id,
        "last_seq": match.last_seq,
        **match_view(match, balls, game.current_innings if game else 1, game.status if game else "live"),
        "result_text": game.result_text if game else None,
    }, balls


_matches = select(Match, Game).outerjoin(Game, Game.id == Match.current_game_id)


@router.get("")
async def list_matches(db: AsyncSession = Depends(get_db)) -> dict:
    result = await db.execute(_matches.order_by(Match.created_at))
    matches = []
    for match, game in result:
        summary, _ = await _snapshot_for_match(db, match, game)
        matches.append(summary)
    return {"matches": matches}


@router.get("/{match_id}/balls")
async def list_balls(
    match_id: str,
    since: int = Query(0, ge=0),
    current: bool = False,
    db: AsyncSession = Depends(get_db),
) -> dict:
    row = (await db.execute(_matches.where(Match.id == match_id))).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found")

    match, game = row
    snapshot, balls = await _snapshot_for_match(db, match, game)
    if not current:
        balls = list(await db.scalars(
            select(Ball)
            .where(Ball.match_id == match_id, Ball.seq > since, Ball.seq <= match.last_seq)
            .order_by(Ball.seq)
        ))
    return {
        "balls": [serialize_ball(ball) for ball in balls if ball.seq > since],
        "last_seq": match.last_seq,
        "scoreboard": snapshot["scoreboard"],
        "prediction_window": snapshot["prediction_window"],
        "result_text": snapshot["result_text"],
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
