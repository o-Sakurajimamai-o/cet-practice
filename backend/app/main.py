"""英语研习室后端入口：FastAPI + SQLite，仅监听 127.0.0.1。

路由前缀 /api；静态前端构建产物由本服务直接托管。
"""
from __future__ import annotations

import hmac
import math
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import db, seed_upgrade
from .common import _safe_source_path
from .version import APP_VERSION, BRAND_NAME

PROJECT = Path(os.environ.get("CET6_PROJECT_DIR", Path(__file__).resolve().parents[2]))
ROOT = Path(os.environ.get("CET_RESOURCE_ROOT", os.environ.get("CET6_RESOURCE_ROOT", PROJECT / "resources")))
PDF_ROOT = Path(os.environ["CET_PDF_RESOURCE_ROOT"]) if os.environ.get("CET_PDF_RESOURCE_ROOT") else None
FRONTEND_DIST = Path(os.environ.get("CET6_FRONTEND_DIST", PROJECT / "frontend" / "dist"))
AUDIO_EDITION = os.environ.get("CET_AUDIO_EDITION", "WithAudio")


def startup() -> None:
    db.init_db()
    if os.environ.get("CET6_SEED_DB"):
        seed_upgrade.upgrade_from_seed(
            db.DB_PATH,
            Path(os.environ["CET6_SEED_DB"]),
            fresh=os.environ.get("CET6_FRESH_DATABASE") == "1",
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    startup()
    yield


app = FastAPI(title=BRAND_NAME, docs_url=None, redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def add_no_cache_for_html(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith(".html") or "." not in path.split("/")[-1]:
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Non-finite numeric input must remain a 422, not break JSON error serialization.
    detail = jsonable_encoder(
        exc.errors(),
        custom_encoder={
            float: lambda value: value if math.isfinite(value) else str(value),
        },
    )
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/api/health")
def local_health():
    return {
        "ok": True,
        "instance_id": getattr(app.state, "instance_id", "source"),
        "version": APP_VERSION,
        "audio_edition": AUDIO_EDITION,
    }


@app.post("/api/local/shutdown")
def local_shutdown(request: Request):
    token = os.environ.get("CET6_INSTANCE_TOKEN", "")
    if not token or not hmac.compare_digest(request.headers.get("X-CET6-Instance", ""), token):
        raise HTTPException(403, "仅允许本机启动器停止此实例")
    server = getattr(app.state, "local_server", None)
    if server is None:
        raise HTTPException(503, "未由便携启动器启动")
    return JSONResponse({"stopping": True}, background=BackgroundTask(setattr, server, "should_exit", True))


from .routers import backup, dictionary, marks, media, packs, papers, review, sessions, settings, updates  # noqa: E402

for _router in (papers.router, sessions.router, review.router, marks.router, backup.router, media.router, settings.router, dictionary.router, packs.router, updates.router):
    app.include_router(_router)

if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="static")

__all__ = [
    "APP_VERSION",
    "AUDIO_EDITION",
    "BRAND_NAME",
    "FRONTEND_DIST",
    "HTTPException",
    "PDF_ROOT",
    "PROJECT",
    "ROOT",
    "_safe_source_path",
    "app",
    "lifespan",
    "startup",
]
