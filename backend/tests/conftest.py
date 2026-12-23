"""Shared fixtures for the Krikbuzz Live backend test suite.

Isolation strategy
------------------
* Every test runs against a fresh in-memory SQLite database
  (``sqlite+aiosqlite:///:memory:``).  ``app.db`` already selects ``StaticPool``
  for ``sqlite`` URLs, so the single DBAPI connection (and therefore the
  ``:memory:`` database itself) is shared by the engine, the request handlers,
  the WebSocket handler and background tasks.
* ``get_redis()`` is patched to return ``None`` in every module that imported
  it, which forces the in-process pub/sub fan-out (``pubsub.PubSubManager``)
  and the in-memory sliding-window rate limiter (``ratelimit``).
* AI commentary scheduling is disabled: commentary is explicitly a
  non-blocking, best-effort side channel (spec §8) and generating it inside
  contract/unit tests would only add nondeterministic extra frames and
  concurrent DB writes on the shared SQLite connection.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

# ---------------------------------------------------------------------------
# Environment must be configured *before* any ``app.*`` import: ``settings``
# and the SQLAlchemy engine are constructed at module import time.
# ---------------------------------------------------------------------------
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"  # deliberately unreachable
os.environ["JWT_SECRET"] = "test-secret-do-not-use-in-prod"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["JWT_EXPIRE_MINUTES"] = "60"
os.environ["ADMIN_EMAIL"] = "admin@krikbuzz.live"
os.environ["ADMIN_PASSWORD"] = "admin123456"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import db as app_db  # noqa: E402
from app.auth import create_access_token, hash_password  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402,F401  (import registers metadata)
    Ball,
    ChatMessage,
    Game,
    Match,
    Prediction,
    User,
)
from app.routers import ask as ask_router  # noqa: E402
from app.services import ai as ai_module  # noqa: E402
from app.services import pubsub as pubsub_module  # noqa: E402
from app.services import ratelimit as ratelimit_module  # noqa: E402
from app.services.pubsub import pubsub_manager  # noqa: E402

FAN_EMAIL = "fan@krikbuzz.live"
FAN_PASSWORD = "fanpass123"
FAN_NAME = "Test Fan"


# ---------------------------------------------------------------------------
# Force the in-memory Redis fallbacks everywhere ``get_redis`` was imported.
# ---------------------------------------------------------------------------
async def _no_redis() -> None:
    return None


app_db.get_redis = _no_redis  # type: ignore[assignment]
pubsub_module.get_redis = _no_redis  # type: ignore[assignment]
ratelimit_module.get_redis = _no_redis  # type: ignore[assignment]
ask_router.get_redis = _no_redis  # type: ignore[assignment]


def _skip_commentary(_ball_data: dict[str, Any]) -> None:
    return None


ai_module.schedule_commentary = _skip_commentary  # type: ignore[assignment]
ai_module.ai_service.schedule_commentary = _skip_commentary  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest_asyncio.fixture(autouse=True)
async def db() -> AsyncIterator[None]:
    """Fresh schema + ``init_db`` seed data for every test.

    ``engine.dispose()`` runs first because ``StaticPool`` keeps a single
    ``aiosqlite`` connection whose internal locks bind to the event loop that
    created it; each pytest test gets its own loop, so the pool must be rebuilt.
    """
    ratelimit_module._memory_hits.clear()
    pubsub_manager._queues.clear()
    pubsub_manager._closed.clear()

    await app_db.engine.dispose()

    async with app_db.engine.begin() as conn:
        await conn.run_sync(app_db.Base.metadata.drop_all)
        await conn.run_sync(app_db.Base.metadata.create_all)

    await app_db.init_db()

    yield

    ratelimit_module._memory_hits.clear()
    pubsub_manager._queues.clear()
    pubsub_manager._closed.clear()
    await app_db.engine.dispose()


@pytest_asyncio.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    """ASGI-transport HTTP client (no network sockets, lifespan run manually)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest_asyncio.fixture
async def admin_token() -> str:
    """JWT for the admin user seeded by ``init_db``."""
    async with app_db.AsyncSessionLocal() as session:
        admin = await session.scalar(select(User).where(User.email == settings.ADMIN_EMAIL))
    assert admin is not None, "init_db must seed the admin user"
    assert admin.role == "admin"
    return create_access_token(admin)


@pytest_asyncio.fixture
async def fan() -> dict[str, Any]:
    """A persisted ``fan`` user plus a ready-to-use bearer token."""
    async with app_db.AsyncSessionLocal() as session:
        user = User(
            email=FAN_EMAIL,
            password_hash=await hash_password(FAN_PASSWORD),
            name=FAN_NAME,
            role="fan",
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "password": FAN_PASSWORD,
            "token": create_access_token(user),
        }


@pytest_asyncio.fixture
async def fan_token(fan: dict[str, Any]) -> str:
    return fan["token"]
