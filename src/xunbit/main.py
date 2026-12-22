from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from xunbit.fnos.client import FnosError
from xunbit.xunlei.client import XunleiError

from xunbit.auth import PUBLIC_UI_PATHS, require_ui_auth
from xunbit.config import get_settings
from xunbit.eventlog import configure as configure_logs
from xunbit.eventlog import info as log_info
from xunbit.qbit.routes import router as qbit_router
from xunbit.service import DownloadService
from xunbit.store import Store
from xunbit.ui_routes import router as ui_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logs(settings.xunbit_data_dir)
    log_info("app", "XunBit 已启动", listen=f"{settings.xunbit_host}:{settings.xunbit_port}")
    store = Store(settings.db_path)
    if not store.list_categories().get("ani-rss"):
        store.save_category("ani-rss", settings.default_save_path)
    service = DownloadService(settings, store)
    app.state.service = service
    try:
        yield
    finally:
        await service.close()


def create_app() -> FastAPI:
    app = FastAPI(title="XunBit", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(qbit_router)
    app.include_router(ui_router)

    @app.middleware("http")
    async def ui_auth_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/ui/") and path not in PUBLIC_UI_PATHS:
            try:
                require_ui_auth(request)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return await call_next(request)

    @app.exception_handler(XunleiError)
    async def xunlei_error_handler(request: Request, exc: XunleiError):
        if request.url.path.startswith("/api/v2/"):
            return PlainTextResponse(str(exc), status_code=409)
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(FnosError)
    async def fnos_error_handler(request: Request, exc: FnosError):
        if request.url.path.startswith("/api/v2/"):
            return PlainTextResponse(str(exc), status_code=502)
        return JSONResponse({"detail": str(exc)}, status_code=502)

    frontend_dist = _frontend_dist()
    if frontend_dist.exists():
        app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")

        @app.get("/{full_path:path}")
        async def spa(full_path: str):
            if full_path.startswith("api/"):
                return FileResponse(frontend_dist / "index.html")
            candidate = frontend_dist / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(frontend_dist / "index.html")

    return app


def _frontend_dist() -> Path:
    override = os.environ.get("XUNBIT_FRONTEND_DIST", "").strip()
    candidates = [
        Path(override) if override else None,
        Path.cwd() / "frontend" / "dist",
        Path(__file__).resolve().parents[2] / "frontend" / "dist",
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            return candidate
    return Path.cwd() / "frontend" / "dist"


app = create_app()


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run("xunbit.main:app", host=settings.xunbit_host, port=settings.xunbit_port, reload=False)
