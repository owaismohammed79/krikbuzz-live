from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: str


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthResponse(BaseModel):
    token: str
    user: UserOut


class PredictionWindow(BaseModel):
    game_id: Optional[int] = None
    innings: int
    over: int
    open: bool


class Scoreboard(BaseModel):
    game_id: Optional[int] = None
    innings: int
    batting_team: str
    bowling_team: str
    runs: int
    wickets: int
    legal_balls: int
    overs: str
    run_rate: float
    target: Optional[int] = None
    required_runs: Optional[int] = None
    required_run_rate: Optional[float] = None
    striker: Optional[str] = None
    non_striker: Optional[str] = None
    bowler: Optional[str] = None
    last_six: list[Any] = Field(default_factory=list)
    last_seq: int = 0


class MatchOut(BaseModel):
    id: str
    title: str
    team_a: str
    team_b: str
    status: str
    overs_limit: int
    game_id: Optional[int] = None
    last_seq: int
    scoreboard: dict[str, Any]
    prediction_window: dict[str, Any]


class MatchesResponse(BaseModel):
    matches: list[MatchOut]


class BallOut(BaseModel):
    id: Optional[int] = None
    match_id: str
    game_id: int
    seq: int
    innings: int
    over_num: int
    ball_in_over: int
    is_legal: bool
    runs_off_bat: int
    extras: int
    extra_type: str
    is_wicket: bool
    wicket_type: Optional[str] = None
    dismissed_batter: Optional[str] = None
    striker: str
    non_striker: str
    bowler: str
    commentary: Optional[str] = None
    created_at: Optional[str] = None


class BallsResponse(BaseModel):
    balls: list[dict[str, Any]]
    last_seq: int
    scoreboard: dict[str, Any]


class SimulateDelivery(BaseModel):
    innings: Optional[int] = None
    over_num: Optional[int] = None
    ball_in_over: Optional[int] = None
    is_legal: Optional[bool] = None
    runs_off_bat: Optional[int] = None
    extras: Optional[int] = None
    extra_type: Optional[str] = None
    is_wicket: Optional[bool] = None
    wicket_type: Optional[str] = None
    dismissed_batter: Optional[str] = None
    striker: Optional[str] = None
    non_striker: Optional[str] = None
    bowler: Optional[str] = None
    commentary: Optional[str] = None


class HealthResponse(BaseModel):
    status: str


class Timestamped(BaseModel):
    created_at: Optional[datetime] = None
