import asyncio
import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import close_redis, init_db
from app.routers import ask, auth, chat, health, matches, predictions, ws
from app.simulator import run_simulator

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")

STATIC_DIR = Path(os.environ.get("STATIC_DIR", "/app/static"))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    simulator_task: asyncio.Task[None] | None = None
    if settings.RUN_EMBEDDED_SIMULATOR:
        simulator_task = asyncio.create_task(
            run_simulator(manage_resources=False),
            name="embedded-simulator",
        )
    try:
        yield
    finally:
        if simulator_task is not None:
            simulator_task.cancel()
            try:
                await simulator_task
            except asyncio.CancelledError:
                pass
        await close_redis()


app = FastAPI(title="Krikbuzz Live", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(matches.router)
app.include_router(predictions.router)
app.include_router(chat.router)
app.include_router(ask.router)
app.include_router(ws.router)


def _resolved_static_dir() -> Path | None:
    if STATIC_DIR.is_dir():
        return STATIC_DIR.resolve()
    return None


_static_root = _resolved_static_dir()
if _static_root is not None:
    _assets_dir = _static_root / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets_dir), name="static-assets")

    def _safe_static_file(full_path: str) -> Path | None:
        if not full_path:
            return None
        candidate = (_static_root / full_path).resolve()
        try:
            candidate.relative_to(_static_root)
        except ValueError:
            return None
        if candidate.is_file():
            return candidate
        return None

    @app.api_route("/", methods=["GET", "HEAD"])
    async def serve_index() -> FileResponse:
        return FileResponse(_static_root / "index.html")

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"])
    async def serve_spa(full_path: str) -> FileResponse:
        # Routers are registered first, but keep API and WebSocket paths out of
        # the SPA fallback even if a client route happens to share a prefix.
        if (
            full_path == "api"
            or full_path.startswith("api/")
            or full_path == "ws"
            or full_path.startswith("ws/")
        ):
            raise HTTPException(status_code=404, detail="Not Found")

        matched = _safe_static_file(full_path)
        if matched is not None:
            return FileResponse(matched)
        return FileResponse(_static_root / "index.html")
