"""Over-bucket prediction scoring and leaderboard aggregation."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Ball, Prediction, User

EXACT_BUCKET_POINTS = 10
ADJACENT_BUCKET_POINTS = 3
INCORRECT_BUCKET_POINTS = 0
BUCKETS = {"0-5": 0, "6-10": 1, "11+": 2}


def runs_to_bucket(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


def calculate_points(predicted: str, actual: str) -> int:
    predicted_rank = BUCKETS.get(predicted)
    actual_rank = BUCKETS.get(actual)
    if predicted_rank is None or actual_rank is None:
        return INCORRECT_BUCKET_POINTS
    distance = abs(predicted_rank - actual_rank)
    if distance == 0:
        return EXACT_BUCKET_POINTS
    if distance == 1:
        return ADJACENT_BUCKET_POINTS
    return INCORRECT_BUCKET_POINTS


async def _over_runs_from_balls(
    db: AsyncSession, game_id: int, innings: int, over_num: int
) -> int:
    result = await db.execute(
        select(Ball).where(
            Ball.game_id == game_id,
            Ball.innings == innings,
            Ball.over_num == over_num,
        )
    )
    total = 0
    for ball in result.scalars().all():
        total += int(ball.runs_off_bat or 0) + int(ball.extras or 0)
    return total


async def score_over_predictions(
    db: AsyncSession,
    match_id: str,
    game_id: int,
    innings: int,
    over_num: int,
    over_runs: Optional[int] = None,
) -> int:
    """Award 10/3/0 points for an over. Safe to call more than once.

    Only rows with ``points_awarded IS NULL`` are touched, so a repeated call
    (or a concurrent one racing on the same over) awards each prediction once.
    Updates are grouped by resulting points, so at most three statements run
    per over instead of one per prediction.
    """
    if over_runs is None:
        over_runs = await _over_runs_from_balls(db, game_id, innings, over_num)

    actual_bucket = runs_to_bucket(int(over_runs))
    points_by_bucket: dict[str, int] = {}
    for bucket in BUCKETS:
        points_by_bucket[bucket] = calculate_points(bucket, actual_bucket)

    scored = 0
    for bucket, points in points_by_bucket.items():
        update_result = await db.execute(
            update(Prediction)
            .where(
                Prediction.match_id == match_id,
                Prediction.game_id == game_id,
                Prediction.innings == innings,
                Prediction.over_num == over_num,
                Prediction.bucket == bucket,
                Prediction.points_awarded.is_(None),
            )
            .values(points_awarded=points)
        )
        scored += int(update_result.rowcount or 0)
    return scored


async def get_leaderboard_entries(db: AsyncSession, match_id: str) -> list[dict[str, Any]]:
    points_expr = func.coalesce(func.sum(func.coalesce(Prediction.points_awarded, 0)), 0)
    exact_expr = func.coalesce(
        func.sum(case((Prediction.points_awarded == EXACT_BUCKET_POINTS, 1), else_=0)),
        0,
    )
    stmt = (
        select(
            Prediction.user_id.label("user_id"),
            User.name.label("name"),
            points_expr.label("points"),
            func.count(Prediction.id).label("predictions_count"),
            exact_expr.label("exact_hits"),
        )
        .join(User, User.id == Prediction.user_id)
        .where(Prediction.match_id == match_id)
        .group_by(Prediction.user_id, User.name)
        .order_by(points_expr.desc(), exact_expr.desc(), Prediction.user_id.asc())
    )
    result = await db.execute(stmt)
    entries: list[dict[str, Any]] = []
    for row in result.all():
        entries.append(
            {
                "user_id": int(row.user_id),
                "name": row.name,
                "points": int(row.points or 0),
                "predictions_count": int(row.predictions_count or 0),
                "exact_hits": int(row.exact_hits or 0),
            }
        )
    return entries
