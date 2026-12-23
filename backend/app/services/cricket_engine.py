"""Pure-Python cricket math, scoreboard derivation, and delivery generation.

This module must stay free of FastAPI, SQLAlchemy, and Redis imports so it can
be unit-tested in isolation.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

ROSTERS: dict[str, dict[str, list[str]]] = {
    "India": {
        "batters": [
            "Rohit Sharma",
            "Shubman Gill",
            "Virat Kohli",
            "Suryakumar Yadav",
            "Rishabh Pant",
            "Hardik Pandya",
            "Ravindra Jadeja",
            "Axar Patel",
            "Kuldeep Yadav",
            "Jasprit Bumrah",
            "Mohammed Siraj",
        ],
        "bowlers": [
            "Jasprit Bumrah",
            "Mohammed Siraj",
            "Hardik Pandya",
            "Kuldeep Yadav",
            "Axar Patel",
            "Ravindra Jadeja",
        ],
    },
    "Australia": {
        # Genuine top-order first: bowlers (Starc, Hazlewood, Zampa) must never
        # open the batting just because of roster order.
        "batters": [
            "Travis Head",
            "David Warner",
            "Mitchell Marsh",
            "Steve Smith",
            "Glenn Maxwell",
            "Marcus Stoinis",
            "Josh Inglis",
            "Pat Cummins",
            "Mitchell Starc",
            "Adam Zampa",
            "Josh Hazlewood",
        ],
        "bowlers": [
            "Pat Cummins",
            "Mitchell Starc",
            "Josh Hazlewood",
            "Adam Zampa",
            "Glenn Maxwell",
            "Marcus Stoinis",
        ],
    },
}

_FALLBACK_ROSTER = {
    "batters": [f"Batter {i}" for i in range(1, 12)],
    "bowlers": [f"Bowler {i}" for i in range(1, 7)],
}

_WICKET_TYPES_LEGAL = ("bowled", "caught", "lbw", "run_out", "stumped")


def _attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _iso_utc(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def roster_for(team: str) -> dict[str, list[str]]:
    if team in ROSTERS:
        return ROSTERS[team]
    for name, roster in ROSTERS.items():
        if name.lower() == str(team).lower():
            return roster
    return _FALLBACK_ROSTER


def batting_bowling_teams(innings: int, team_a: str, team_b: str) -> tuple[str, str]:
    if innings == 2:
        return team_b, team_a
    return team_a, team_b


def is_legal_delivery(extra_type: str | None) -> bool:
    return (extra_type or "none") not in ("wide", "noball")


def serialize_ball(ball: Any) -> dict[str, Any]:
    return {
        "id": _attr(ball, "id"),
        "match_id": _attr(ball, "match_id"),
        "game_id": _attr(ball, "game_id"),
        "seq": _attr(ball, "seq"),
        "innings": _attr(ball, "innings"),
        "over_num": _attr(ball, "over_num"),
        "ball_in_over": _attr(ball, "ball_in_over"),
        "is_legal": bool(_attr(ball, "is_legal", True)),
        "runs_off_bat": int(_attr(ball, "runs_off_bat", 0) or 0),
        "extras": int(_attr(ball, "extras", 0) or 0),
        "extra_type": _attr(ball, "extra_type", "none") or "none",
        "is_wicket": bool(_attr(ball, "is_wicket", False)),
        "wicket_type": _attr(ball, "wicket_type"),
        "dismissed_batter": _attr(ball, "dismissed_batter"),
        "striker": _attr(ball, "striker"),
        "non_striker": _attr(ball, "non_striker"),
        "bowler": _attr(ball, "bowler"),
        "commentary": _attr(ball, "commentary"),
        "created_at": _iso_utc(_attr(ball, "created_at")),
    }


def _balls_for_innings(balls: Iterable[Any], innings: int, game_id: Any = None) -> list[Any]:
    selected = []
    for ball in balls:
        if game_id is not None and _attr(ball, "game_id") not in (None, game_id):
            continue
        if int(_attr(ball, "innings", 0) or 0) == innings:
            selected.append(ball)
    selected.sort(key=lambda b: int(_attr(b, "seq", 0) or 0))
    return selected


def _team_runs(ball: Any) -> int:
    return int(_attr(ball, "runs_off_bat", 0) or 0) + int(_attr(ball, "extras", 0) or 0)


def _batter_runs(ball: Any) -> int:
    extra_type = _attr(ball, "extra_type", "none") or "none"
    if extra_type in ("bye", "legbye"):
        return 0
    return int(_attr(ball, "runs_off_bat", 0) or 0)


def _bowler_runs(ball: Any) -> int:
    extra_type = _attr(ball, "extra_type", "none") or "none"
    runs = int(_attr(ball, "runs_off_bat", 0) or 0)
    extras = int(_attr(ball, "extras", 0) or 0)
    if extra_type in ("bye", "legbye"):
        return 0
    if extra_type in ("wide", "noball"):
        return runs + extras
    return runs


def _counts_as_ball_faced(ball: Any) -> bool:
    extra_type = _attr(ball, "extra_type", "none") or "none"
    return extra_type != "wide"


def _bowler_credited_wicket(ball: Any) -> bool:
    if not _attr(ball, "is_wicket", False):
        return False
    return (_attr(ball, "wicket_type") or "") != "run_out"


def _legal_count(balls: Iterable[Any]) -> int:
    return sum(1 for ball in balls if _attr(ball, "is_legal", True))


def _wicket_count(balls: Iterable[Any]) -> int:
    return sum(1 for ball in balls if _attr(ball, "is_wicket", False))


def _innings_runs(balls: Iterable[Any]) -> int:
    return sum(_team_runs(ball) for ball in balls)


def format_overs(legal_balls: int) -> str:
    return f"{legal_balls // 6}.{legal_balls % 6}"


def run_rate(total_runs: int, legal_balls: int) -> float:
    if legal_balls <= 0:
        return 0.0
    return round(total_runs * 6 / legal_balls, 2)


def _compact_ball(ball: Any) -> str:
    extra_type = _attr(ball, "extra_type", "none") or "none"
    extras = int(_attr(ball, "extras", 0) or 0)
    runs_off_bat = int(_attr(ball, "runs_off_bat", 0) or 0)
    if _attr(ball, "is_wicket", False):
        return "W"
    if extra_type == "wide":
        return "Wd" if extras <= 1 else f"{extras}Wd"
    if extra_type == "noball":
        total = runs_off_bat + extras
        return "Nb" if total <= 1 else f"{total}Nb"
    if extra_type == "bye":
        return f"{extras}B" if extras else "B"
    if extra_type == "legbye":
        return f"{extras}Lb" if extras else "Lb"
    return str(runs_off_bat)


def _strike_rotates(ball: Any) -> bool:
    extra_type = _attr(ball, "extra_type", "none") or "none"
    runs_off_bat = int(_attr(ball, "runs_off_bat", 0) or 0)
    extras = int(_attr(ball, "extras", 0) or 0)
    if extra_type == "wide":
        completed = max(0, extras - 1)
        return completed % 2 == 1
    if extra_type in ("bye", "legbye"):
        return extras % 2 == 1
    if extra_type == "noball":
        return (runs_off_bat + max(0, extras - 1)) % 2 == 1
    return runs_off_bat % 2 == 1


def _next_batter(batters: list[str], used: set[str]) -> Optional[str]:
    for name in batters:
        if name not in used:
            return name
    return None


def crease_state(
    balls: Iterable[Any],
    innings: int,
    team_a: str,
    team_b: str,
    game_id: Any = None,
) -> dict[str, Optional[str]]:
    batting_team, bowling_team = batting_bowling_teams(innings, team_a, team_b)
    batting = roster_for(batting_team)["batters"]
    bowling = roster_for(bowling_team)["bowlers"]
    innings_balls = _balls_for_innings(balls, innings, game_id)

    striker = batting[0] if batting else None
    non_striker = batting[1] if len(batting) > 1 else None
    used = {name for name in (striker, non_striker) if name}
    bowler = bowling[0] if bowling else None
    last_over_bowler: Optional[str] = None
    legal_in_over = 0
    current_over = 1

    if not innings_balls:
        return {
            "striker": striker,
            "non_striker": non_striker,
            "bowler": bowler,
            "over_num": 1,
            "ball_in_over": 0,
            "legal_in_over": 0,
        }

    for ball in innings_balls:
        striker = _attr(ball, "striker") or striker
        non_striker = _attr(ball, "non_striker") or non_striker
        bowler = _attr(ball, "bowler") or bowler
        used.add(striker)
        used.add(non_striker)
        current_over = int(_attr(ball, "over_num", current_over) or current_over)
        if _attr(ball, "is_legal", True):
            legal_in_over += 1

        if _attr(ball, "is_wicket", False):
            dismissed = _attr(ball, "dismissed_batter") or striker
            replacement = _next_batter(batting, used)
            if dismissed == non_striker:
                non_striker = replacement
            else:
                striker = replacement
            if replacement:
                used.add(replacement)

        if _strike_rotates(ball) and striker and non_striker:
            striker, non_striker = non_striker, striker

        if _attr(ball, "is_legal", True) and legal_in_over >= 6:
            last_over_bowler = bowler
            legal_in_over = 0
            current_over += 1
            if striker and non_striker:
                striker, non_striker = non_striker, striker
            bowler = _choose_bowler(bowling, innings_balls, last_over_bowler, current_over)

    last = innings_balls[-1]
    ball_in_over = int(_attr(last, "ball_in_over", legal_in_over) or 0)
    if _attr(last, "is_legal", True) and int(_attr(last, "ball_in_over", 0) or 0) >= 6:
        ball_in_over = 0

    return {
        "striker": striker,
        "non_striker": non_striker,
        "bowler": bowler,
        "over_num": current_over,
        "ball_in_over": ball_in_over,
        "legal_in_over": legal_in_over,
    }


def _choose_bowler(
    bowlers: list[str],
    innings_balls: list[Any],
    last_over_bowler: Optional[str],
    upcoming_over: int,
) -> Optional[str]:
    if not bowlers:
        return last_over_bowler
    overs_bowled: dict[str, int] = {name: 0 for name in bowlers}
    seen_overs: set[tuple[str, int]] = set()
    for ball in innings_balls:
        name = _attr(ball, "bowler")
        over_num = int(_attr(ball, "over_num", 0) or 0)
        if name and (name, over_num) not in seen_overs:
            seen_overs.add((name, over_num))
            overs_bowled[name] = overs_bowled.get(name, 0) + 1
    ranked = sorted(
        bowlers,
        key=lambda name: (
            name == last_over_bowler,
            overs_bowled.get(name, 0),
            bowlers.index(name),
        ),
    )
    for name in ranked:
        if name != last_over_bowler:
            return name
    return ranked[0]


def innings_complete(balls: Iterable[Any], innings: int, overs_limit: int, innings1_total: Optional[int] = None) -> bool:
    innings_balls = _balls_for_innings(balls, innings)
    legal = _legal_count(innings_balls)
    wickets = _wicket_count(innings_balls)
    runs = _innings_runs(innings_balls)
    if wickets >= 10 or legal >= overs_limit * 6:
        return True
    if innings == 2 and innings1_total is not None and runs > innings1_total:
        return True
    return False


def compute_scoreboard(
    balls: Iterable[Any],
    innings: int,
    team_a: str,
    team_b: str,
    overs_limit: int,
    game_id: Any,
    last_seq: int,
    innings1_total: Optional[int] = None,
) -> dict[str, Any]:
    batting_team, bowling_team = batting_bowling_teams(innings, team_a, team_b)
    game_balls = [b for b in balls if game_id is None or _attr(b, "game_id") in (None, game_id)]
    innings_balls = _balls_for_innings(game_balls, innings, game_id)
    if innings == 2 and innings1_total is None:
        innings1_total = _innings_runs(_balls_for_innings(game_balls, 1, game_id))

    runs = _innings_runs(innings_balls)
    wickets = _wicket_count(innings_balls)
    legal_balls = _legal_count(innings_balls)
    crease = crease_state(game_balls, innings, team_a, team_b, game_id)
    last_six = [_compact_ball(ball) for ball in innings_balls[-6:]]

    target = None
    required_runs = None
    required_run_rate = None
    if innings == 2 and innings1_total is not None:
        target = innings1_total + 1
        required_runs = max(0, target - runs)
        remaining_balls = max(0, overs_limit * 6 - legal_balls)
        if required_runs == 0:
            required_run_rate = 0.0
        elif remaining_balls > 0:
            required_run_rate = round(required_runs * 6 / remaining_balls, 2)
        else:
            required_run_rate = 0.0

    return {
        "game_id": game_id,
        "innings": innings,
        "batting_team": batting_team,
        "bowling_team": bowling_team,
        "runs": runs,
        "wickets": wickets,
        "legal_balls": legal_balls,
        "overs": format_overs(legal_balls),
        "run_rate": run_rate(runs, legal_balls),
        "target": target,
        "required_runs": required_runs,
        "required_run_rate": required_run_rate,
        "striker": crease["striker"],
        "non_striker": crease["non_striker"],
        "bowler": crease["bowler"],
        "last_six": last_six,
        "last_seq": last_seq,
    }


def compute_prediction_window(
    balls: Iterable[Any],
    game_id: Any,
    current_innings: int,
    overs_limit: int,
    game_status: str,
) -> dict[str, Any]:
    closed = {"game_id": game_id, "innings": current_innings, "over": overs_limit, "open": False}
    if game_status != "live":
        return closed

    game_balls = [b for b in balls if game_id is None or _attr(b, "game_id") in (None, game_id)]
    innings1_total = _innings_runs(_balls_for_innings(game_balls, 1, game_id))
    innings1_done = innings_complete(game_balls, 1, overs_limit)
    innings2_done = innings_complete(game_balls, 2, overs_limit, innings1_total)

    if current_innings >= 2 or innings1_done:
        if innings2_done:
            return {"game_id": game_id, "innings": 2, "over": overs_limit, "open": False}
        innings_balls = _balls_for_innings(game_balls, 2, game_id)
        if not innings_balls:
            return {"game_id": game_id, "innings": 2, "over": 1, "open": True}
        last_over = max(int(_attr(b, "over_num", 1) or 1) for b in innings_balls)
        if last_over >= overs_limit:
            return {"game_id": game_id, "innings": 2, "over": overs_limit, "open": False}
        return {"game_id": game_id, "innings": 2, "over": last_over + 1, "open": True}

    innings_balls = _balls_for_innings(game_balls, 1, game_id)
    if not innings_balls:
        return {"game_id": game_id, "innings": 1, "over": 1, "open": True}
    last_over = max(int(_attr(b, "over_num", 1) or 1) for b in innings_balls)
    if last_over >= overs_limit:
        return {"game_id": game_id, "innings": 2, "over": 1, "open": True}
    return {"game_id": game_id, "innings": 1, "over": last_over + 1, "open": True}


def _batter_card(balls: list[Any], batting_team: str) -> list[dict[str, Any]]:
    roster = roster_for(batting_team)["batters"]
    stats: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    def ensure(name: str) -> dict[str, Any]:
        if name not in stats:
            stats[name] = {
                "name": name,
                "runs": 0,
                "balls": 0,
                "fours": 0,
                "sixes": 0,
                "out": False,
                "dismissal": None,
            }
            order.append(name)
        return stats[name]

    for name in roster[:2]:
        ensure(name)

    for ball in balls:
        striker = _attr(ball, "striker")
        if striker:
            card = ensure(striker)
            if _counts_as_ball_faced(ball):
                card["balls"] += 1
            scored = _batter_runs(ball)
            card["runs"] += scored
            extra_type = _attr(ball, "extra_type", "none") or "none"
            if extra_type not in ("bye", "legbye", "wide"):
                if scored == 4:
                    card["fours"] += 1
                elif scored == 6:
                    card["sixes"] += 1
        if _attr(ball, "is_wicket", False):
            dismissed = _attr(ball, "dismissed_batter") or striker
            if dismissed:
                card = ensure(dismissed)
                card["out"] = True
                card["dismissal"] = _attr(ball, "wicket_type")

    result = []
    for name in order:
        card = stats[name]
        balls_faced = card["balls"]
        card["strike_rate"] = round(card["runs"] * 100 / balls_faced, 2) if balls_faced else 0.0
        result.append(card)
    return result


def _bowler_card(balls: list[Any]) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    over_runs: dict[tuple[str, int], int] = {}
    over_legal: dict[tuple[str, int], int] = {}

    for ball in balls:
        name = _attr(ball, "bowler")
        if not name:
            continue
        if name not in stats:
            stats[name] = {"name": name, "legal_balls": 0, "runs": 0, "wickets": 0, "maidens": 0}
            order.append(name)
        card = stats[name]
        if _attr(ball, "is_legal", True):
            card["legal_balls"] += 1
        conceded = _bowler_runs(ball)
        card["runs"] += conceded
        if _bowler_credited_wicket(ball):
            card["wickets"] += 1
        key = (name, int(_attr(ball, "over_num", 0) or 0))
        over_runs[key] = over_runs.get(key, 0) + conceded
        if _attr(ball, "is_legal", True):
            over_legal[key] = over_legal.get(key, 0) + 1

    for key, legal in over_legal.items():
        if legal >= 6 and over_runs.get(key, 0) == 0:
            stats[key[0]]["maidens"] += 1

    result = []
    for name in order:
        card = stats[name]
        legal = card["legal_balls"]
        card["overs"] = format_overs(legal)
        card["economy"] = round(card["runs"] * 6 / legal, 2) if legal else 0.0
        result.append(card)
    return result


def _over_totals(balls: list[Any]) -> list[dict[str, Any]]:
    totals: dict[int, dict[str, int]] = {}
    for ball in balls:
        over_num = int(_attr(ball, "over_num", 0) or 0)
        bucket = totals.setdefault(over_num, {"over": over_num, "runs": 0, "wickets": 0, "legal_balls": 0})
        bucket["runs"] += _team_runs(ball)
        if _attr(ball, "is_wicket", False):
            bucket["wickets"] += 1
        if _attr(ball, "is_legal", True):
            bucket["legal_balls"] += 1
    return [totals[k] for k in sorted(totals)]


def _fall_of_wickets(balls: list[Any]) -> list[dict[str, Any]]:
    fow = []
    runs = 0
    wickets = 0
    legal = 0
    for ball in balls:
        runs += _team_runs(ball)
        if _attr(ball, "is_legal", True):
            legal += 1
        if _attr(ball, "is_wicket", False):
            wickets += 1
            fow.append(
                {
                    "wicket": wickets,
                    "runs": runs,
                    "overs": format_overs(legal),
                    "batter": _attr(ball, "dismissed_batter") or _attr(ball, "striker"),
                    "wicket_type": _attr(ball, "wicket_type"),
                    "bowler": _attr(ball, "bowler"),
                }
            )
    return fow


def compute_verified_match_facts(match: Any, game: Any, balls: Iterable[Any]) -> dict[str, Any]:
    match_id = _attr(match, "id")
    team_a = _attr(match, "team_a")
    team_b = _attr(match, "team_b")
    overs_limit = int(_attr(match, "overs_limit", 5) or 5)
    last_seq = int(_attr(match, "last_seq", 0) or 0)
    game_id = _attr(game, "id")
    current_innings = int(_attr(game, "current_innings", 1) or 1)
    game_status = _attr(game, "status", "live") or "live"

    game_balls = [b for b in balls if game_id is None or _attr(b, "game_id") in (None, game_id)]
    game_balls.sort(key=lambda b: int(_attr(b, "seq", 0) or 0))
    innings1_balls = _balls_for_innings(game_balls, 1, game_id)
    innings2_balls = _balls_for_innings(game_balls, 2, game_id)
    innings1_total = _innings_runs(innings1_balls)

    scoreboards = {
        "1": compute_scoreboard(
            game_balls, 1, team_a, team_b, overs_limit, game_id, last_seq, innings1_total=None
        ),
        "2": compute_scoreboard(
            game_balls, 2, team_a, team_b, overs_limit, game_id, last_seq, innings1_total=innings1_total
        )
        if innings2_balls or current_innings == 2
        else None,
    }

    batting1, bowling1 = batting_bowling_teams(1, team_a, team_b)
    batting2, bowling2 = batting_bowling_teams(2, team_a, team_b)

    return {
        "match": {
            "id": match_id,
            "title": _attr(match, "title"),
            "team_a": team_a,
            "team_b": team_b,
            "status": _attr(match, "status"),
            "overs_limit": overs_limit,
            "last_seq": last_seq,
        },
        "game_id": game_id,
        "game_status": game_status,
        "current_innings": current_innings,
        "scoreboards": scoreboards,
        "batters": {
            "1": _batter_card(innings1_balls, batting1),
            "2": _batter_card(innings2_balls, batting2),
        },
        "bowlers": {
            "1": _bowler_card(innings1_balls),
            "2": _bowler_card(innings2_balls),
        },
        "over_totals": {
            "1": _over_totals(innings1_balls),
            "2": _over_totals(innings2_balls),
        },
        "fall_of_wickets": {
            "1": _fall_of_wickets(innings1_balls),
            "2": _fall_of_wickets(innings2_balls),
        },
        "recent_balls": [serialize_ball(ball) for ball in game_balls[-12:]],
        "bowling_teams": {"1": bowling1, "2": bowling2},
    }


def generate_next_delivery(
    balls: Iterable[Any],
    innings: int,
    team_a: str,
    team_b: str,
    overs_limit: int,
) -> dict[str, Any]:
    game_balls = list(balls)
    crease = crease_state(game_balls, innings, team_a, team_b)
    innings_balls = _balls_for_innings(game_balls, innings)
    legal_in_over = 0
    over_num = int(crease["over_num"] or 1)
    if innings_balls:
        last_over = int(_attr(innings_balls[-1], "over_num", 1) or 1)
        legal_in_over = sum(
            1
            for ball in innings_balls
            if int(_attr(ball, "over_num", 0) or 0) == last_over and _attr(ball, "is_legal", True)
        )
        if legal_in_over >= 6:
            over_num = last_over + 1
            legal_in_over = 0
        else:
            over_num = last_over

    over_num = min(over_num, overs_limit)
    striker = crease["striker"]
    non_striker = crease["non_striker"]
    bowler = crease["bowler"]

    roll = random.random()
    extra_type = "none"
    runs_off_bat = 0
    extras = 0
    is_wicket = False
    wicket_type = None
    dismissed_batter = None

    if roll < 0.04:
        extra_type = "wide"
        extras = 1 if random.random() < 0.85 else random.choice([2, 3, 5])
    elif roll < 0.06:
        extra_type = "noball"
        extras = 1
        runs_off_bat = random.choices([0, 1, 2, 4, 6], weights=[45, 25, 10, 15, 5])[0]
    elif roll < 0.08:
        extra_type = random.choice(["bye", "legbye"])
        extras = random.choice([1, 1, 1, 2, 4])
    elif roll < 0.13:
        is_wicket = True
        wicket_type = random.choice(_WICKET_TYPES_LEGAL)
        dismissed_batter = non_striker if wicket_type == "run_out" and random.random() < 0.25 else striker
    else:
        runs_off_bat = random.choices([0, 1, 2, 3, 4, 6], weights=[38, 32, 10, 2, 12, 6])[0]

    is_legal = is_legal_delivery(extra_type)
    ball_in_over = legal_in_over + 1 if is_legal else legal_in_over

    return {
        "innings": innings,
        "over_num": over_num,
        "ball_in_over": ball_in_over,
        "is_legal": is_legal,
        "runs_off_bat": runs_off_bat,
        "extras": extras,
        "extra_type": extra_type,
        "is_wicket": is_wicket,
        "wicket_type": wicket_type,
        "dismissed_batter": dismissed_batter,
        "striker": striker,
        "non_striker": non_striker,
        "bowler": bowler,
        "commentary": None,
    }
