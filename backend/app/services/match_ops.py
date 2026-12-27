from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Ball, ChatMessage, Game, Match
from app.services.cricket_engine import (
    compute_prediction_window,
    compute_scoreboard,
    generate_next_delivery,
    innings_complete,
    is_legal_delivery,
    serialize_ball,
)


async def _dialect_name(db: AsyncSession) -> str:
    conn = await db.connection()
    return conn.dialect.name


async def lock_match(db: AsyncSession, match_id: str) -> Optional[Match]:
    dialect = await _dialect_name(db)
    if dialect == "sqlite":
        result = await db.execute(select(Match).where(Match.id == match_id))
        return result.scalar_one_or_none()
    await db.execute(
        text("SELECT * FROM matches WHERE id = :match_id FOR UPDATE"),
        {"match_id": match_id},
    )
    return await db.get(Match, match_id)


async def _ensure_live_game(db: AsyncSession, match: Match) -> Game:
    game = await db.get(Game, match.current_game_id) if match.current_game_id else None
    if game is not None and game.status == "live":
        return game

    last_number = await db.scalar(select(func.max(Game.game_number)).where(Game.match_id == match.id))
    next_number = int(last_number or 0) + 1
    game = Game(
        match_id=match.id,
        game_number=next_number,
        current_innings=1,
        status="live",
    )
    db.add(game)
    await db.flush()
    match.current_game_id = game.id
    match.status = "live"
    return game


async def load_game_balls(db: AsyncSession, game_id: int) -> list[Ball]:
    result = await db.execute(select(Ball).where(Ball.game_id == game_id).order_by(Ball.seq.asc()))
    return list(result.scalars().all())


async def clear_match_chat(db: AsyncSession, match_id: str) -> None:
    """Drop every fan-chat row for ``match_id``. Caller commits."""
    await db.execute(delete(ChatMessage).where(ChatMessage.match_id == match_id))


def _merge_delivery(generated: dict[str, Any], override: Optional[dict[str, Any]]) -> dict[str, Any]:
    delivery = dict(generated)
    if override:
        for key, value in override.items():
            if value is not None and key in {
                "innings",
                "over_num",
                "ball_in_over",
                "is_legal",
                "runs_off_bat",
                "extras",
                "extra_type",
                "is_wicket",
                "wicket_type",
                "dismissed_batter",
                "striker",
                "non_striker",
                "bowler",
                "commentary",
            }:
                delivery[key] = value
    extra_type = delivery.get("extra_type") or "none"
    delivery["extra_type"] = extra_type
    delivery["is_legal"] = is_legal_delivery(extra_type)
    delivery["runs_off_bat"] = int(delivery.get("runs_off_bat") or 0)
    delivery["extras"] = int(delivery.get("extras") or 0)
    delivery["is_wicket"] = bool(delivery.get("is_wicket"))
    if not delivery["is_wicket"]:
        delivery["wicket_type"] = None
        delivery["dismissed_batter"] = None
    elif not delivery.get("dismissed_batter"):
        delivery["dismissed_batter"] = delivery.get("striker")
    return delivery


def _result_text(match: Match, innings1_runs: int, innings2_runs: int, innings2_wickets: int) -> str:
    if innings2_runs > innings1_runs:
        wickets_left = max(0, 10 - innings2_wickets)
        unit = "wicket" if wickets_left == 1 else "wickets"
        return f"{match.team_b} won by {wickets_left} {unit}"
    if innings2_runs < innings1_runs:
        margin = innings1_runs - innings2_runs
        unit = "run" if margin == 1 else "runs"
        return f"{match.team_a} won by {margin} {unit}"
    return "Match tied"


async def _publish(match_id: str, payload: dict[str, Any]) -> None:
    try:
        from app.services.pubsub import pubsub_manager

        await pubsub_manager.publish_event(match_id, payload)
    except Exception:
        return


async def _score_completed_over(
    db: AsyncSession,
    match_id: str,
    game_id: int,
    innings: int,
    over_num: int,
    over_runs: int,
) -> Any:
    try:
        from app.services.predictions import score_over_predictions

        return await score_over_predictions(
            db,
            match_id=match_id,
            game_id=game_id,
            innings=innings,
            over_num=over_num,
            over_runs=over_runs,
        )
    except Exception:
        return None


async def _leaderboard_entries(db: AsyncSession, match_id: str) -> list[dict[str, Any]]:
    try:
        from app.services.predictions import get_leaderboard_entries

        return await get_leaderboard_entries(db, match_id)
    except Exception:
        return []


def _schedule_commentary(ball_dict: dict[str, Any]) -> None:
    try:
        from app.services import ai as ai_service

        ai_service.schedule_commentary(ball_dict)
    except Exception:
        return


def match_view(
    match: Match, balls: list[Ball], innings: int, game_status: str,
) -> dict[str, Any]:
    """Score and next prediction for the same game prefix, live or replayed."""
    game_id = balls[-1].game_id if balls else match.current_game_id
    seq = balls[-1].seq if balls else match.last_seq
    return {
        "scoreboard": compute_scoreboard(
            balls, innings, match.team_a, match.team_b, match.overs_limit, game_id, seq,
        ),
        "prediction_window": compute_prediction_window(
            balls, game_id, innings, match.overs_limit, game_status,
        ),
    }


async def record_delivery(
    db: AsyncSession,
    match_id: str,
    delivery_override: dict | None = None,
) -> dict:
    match = await lock_match(db, match_id)
    if match is None:
        raise LookupError(f"Match '{match_id}' not found")

    previous_game_id = match.current_game_id
    game = await _ensure_live_game(db, match)
    opened_new_game = previous_game_id is not None and game.id != previous_game_id
    chat_cleared = False
    if opened_new_game:
        await clear_match_chat(db, match.id)
        chat_cleared = True
    balls = await load_game_balls(db, game.id)
    innings = int(game.current_innings or 1)

    generated = generate_next_delivery(
        balls,
        innings,
        match.team_a,
        match.team_b,
        match.overs_limit,
    )
    delivery = _merge_delivery(generated, delivery_override)
    delivery["innings"] = innings

    match.last_seq = int(match.last_seq or 0) + 1
    ball = Ball(
        match_id=match.id,
        game_id=game.id,
        seq=match.last_seq,
        innings=innings,
        over_num=int(delivery["over_num"]),
        ball_in_over=int(delivery["ball_in_over"]),
        is_legal=bool(delivery["is_legal"]),
        runs_off_bat=int(delivery["runs_off_bat"]),
        extras=int(delivery["extras"]),
        extra_type=str(delivery["extra_type"]),
        is_wicket=bool(delivery["is_wicket"]),
        wicket_type=delivery.get("wicket_type"),
        dismissed_batter=delivery.get("dismissed_batter"),
        striker=str(delivery["striker"]),
        non_striker=str(delivery["non_striker"]),
        bowler=str(delivery["bowler"]),
        commentary=delivery.get("commentary"),
        created_at=datetime.now(timezone.utc),
    )
    db.add(ball)
    await db.flush()
    balls.append(ball)

    innings_balls = [b for b in balls if b.innings == innings]
    over_num = ball.over_num
    legal_in_over = sum(1 for b in innings_balls if b.over_num == over_num and b.is_legal)
    innings1_total = sum((b.runs_off_bat or 0) + (b.extras or 0) for b in balls if b.innings == 1)
    innings_ended = innings_complete(
        balls,
        innings,
        match.overs_limit,
        innings1_total if innings == 2 else None,
    )
    over_ended = legal_in_over >= 6 or innings_ended

    leaderboard_payload = None
    if over_ended:
        over_runs = sum(
            (b.runs_off_bat or 0) + (b.extras or 0)
            for b in innings_balls
            if b.over_num == over_num
        )
        await _score_completed_over(db, match.id, game.id, innings, over_num, over_runs)
        leaderboard_payload = {
            "type": "leaderboard",
            "matchId": match.id,
            "game_id": game.id,
            "innings": innings,
            "over": over_num,
            "leaderboard": await _leaderboard_entries(db, match.id),
        }

    if innings == 1 and innings_ended:
        game.current_innings = 2
    elif innings == 2 and innings_ended:
        innings2_runs = sum((b.runs_off_bat or 0) + (b.extras or 0) for b in balls if b.innings == 2)
        innings2_wickets = sum(1 for b in balls if b.innings == 2 and b.is_wicket)
        game.status = "completed"
        game.result_text = _result_text(match, innings1_total, innings2_runs, innings2_wickets)
        await clear_match_chat(db, match.id)
        chat_cleared = True

    ball_dict = serialize_ball(ball)
    payload = {
        "type": "ball",
        "matchId": match.id,
        **ball_dict,
        **match_view(match, balls, game.current_innings, game.status),
    }
    if game.status == "completed":
        payload["result_text"] = game.result_text

    await db.commit()

    await _publish(match.id, payload)
    if leaderboard_payload is not None:
        await _publish(match.id, leaderboard_payload)
    if chat_cleared:
        await _publish(match.id, {"type": "chat_clear", "matchId": match.id})
    _schedule_commentary(ball_dict)
    return payload
