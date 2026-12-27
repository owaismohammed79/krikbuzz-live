from collections.abc import AsyncGenerator
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool

from app.config import settings

# libpq sslmode values that mean the client should open a TLS session.
_SSL_REQUESTED_MODES = frozenset({"allow", "prefer", "require", "verify-ca", "verify-full"})


class Base(DeclarativeBase):
    pass


def normalize_database_url(url: str) -> tuple[str, dict]:
    """Adapt provider Postgres URLs for SQLAlchemy's asyncpg dialect.

    SQLite URLs used by the test suite are returned unchanged. Railway and
    similar hosts typically inject ``postgres://`` or ``postgresql://`` plus
    libpq query params such as ``sslmode`` that asyncpg does not accept.
    """
    if url.startswith("sqlite"):
        return url, {}

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url.removeprefix("postgresql://")

    extra: dict = {}
    parsed = urlparse(url)
    query_items = parse_qsl(parsed.query, keep_blank_values=True)
    if not any(key.lower() == "sslmode" for key, _ in query_items):
        return url, extra

    sslmode_value = ""
    kept: list[tuple[str, str]] = []
    for key, value in query_items:
        lowered = key.lower()
        if lowered == "sslmode":
            sslmode_value = value.lower()
            continue
        if lowered == "channel_binding":
            continue
        kept.append((key, value))

    url = urlunparse(parsed._replace(query=urlencode(kept)))
    if sslmode_value in _SSL_REQUESTED_MODES:
        extra["connect_args"] = {"ssl": "require"}
    return url, extra


def _engine_kwargs(url: str) -> dict:
    kwargs: dict = {"echo": False, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        kwargs["poolclass"] = StaticPool
        kwargs.pop("pool_pre_ping", None)
    return kwargs


_database_url, _database_extra = normalize_database_url(settings.DATABASE_URL)
_engine_options = _engine_kwargs(_database_url)
if "connect_args" in _database_extra:
    _engine_options["connect_args"] = {
        **_engine_options.get("connect_args", {}),
        **_database_extra["connect_args"],
    }

engine = create_async_engine(_database_url, **_engine_options)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

_redis: Optional[Redis] = None


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def get_redis() -> Redis | None:
    global _redis
    if _redis is not None:
        return _redis
    try:
        client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
        await client.ping()
        _redis = client
        return _redis
    except Exception:
        _redis = None
        return None


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        try:
            await _redis.aclose()
        except Exception:
            pass
        _redis = None


async def init_db() -> None:
    from app.auth import hash_password
    from app.models import Ball, ChatMessage, Game, Match, Prediction, User  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == settings.ADMIN_EMAIL))
        if admin is None:
            session.add(
                User(
                    email=settings.ADMIN_EMAIL,
                    password_hash=await hash_password(settings.ADMIN_PASSWORD),
                    name="Krikbuzz Admin",
                    role="admin",
                )
            )

        match = await session.get(Match, "demo")
        if match is None:
            match = Match(
                id="demo",
                title="India vs Australia — Live Demo",
                team_a="India",
                team_b="Australia",
                status="live",
                overs_limit=5,
                last_seq=0,
            )
            session.add(match)
            await session.flush()

        game = None
        if match.current_game_id is not None:
            game = await session.get(Game, match.current_game_id)
        if game is None:
            existing = await session.scalar(
                select(Game).where(Game.match_id == "demo").order_by(Game.game_number.desc())
            )
            if existing is None:
                game = Game(
                    match_id="demo",
                    game_number=1,
                    current_innings=1,
                    status="live",
                )
                session.add(game)
                await session.flush()
            else:
                game = existing
            match.current_game_id = game.id

        await session.commit()

    await get_redis()
