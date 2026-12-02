"""FastAPI application factory for Voice Lab Studio."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from voice_lab_studio import __version__
from voice_lab_studio.config import StudioSettings
from voice_lab_studio.db import StudioDB
from voice_lab_studio.deps import StudioContext, get_ctx, get_current_user
from voice_lab_studio.jobs import JobManager
from voice_lab_studio.routes import admin, api_keys, auth, history, jobs, tts, voices
from voice_lab_studio.worker_client import (
    HTTPWorkerClient,
    VoiceSyncService,
    WorkerClientProtocol,
    WorkerError,
    WorkerPoolClient,
)

log = logging.getLogger("voice_lab_studio")


def create_app(
    settings: StudioSettings | None = None,
    worker: WorkerClientProtocol | None = None,
    worker_factory: Callable[[str, str | None, float], WorkerClientProtocol] | None = None,
) -> FastAPI:
    cfg = settings or StudioSettings.from_env()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.voices_dir.mkdir(parents=True, exist_ok=True)
    cfg.outputs_dir.mkdir(parents=True, exist_ok=True)

    jwt_secret = cfg.resolve_jwt_secret()
    db = StudioDB(cfg.db_path)
    db.seed_default_workers_if_empty(
        cfg.resolved_worker_urls,
        default_api_key=cfg.worker_api_key,
    )

    fallback_factory = worker_factory or (
        lambda url, key, to: HTTPWorkerClient(url, api_key=key, timeout=to)
    )
    if worker is not None:
        primary_url = cfg.resolved_worker_urls[0] if cfg.resolved_worker_urls else ""

        def _client_factory(url: str, key: str | None, to: float) -> WorkerClientProtocol:
            if url.rstrip("/") == primary_url:
                return worker
            return fallback_factory(url, key, to)
    else:
        _client_factory = fallback_factory

    worker_pool = WorkerPoolClient(
        db,
        timeout=cfg.worker_timeout,
        client_factory=_client_factory,
    )
    sync_service = VoiceSyncService(db, worker_pool)
    job_manager = JobManager(db, sync_service, cfg.outputs_dir)
    ctx = StudioContext(
        settings=cfg,
        jwt_secret=jwt_secret,
        db=db,
        worker=worker_pool,
        pool=worker_pool,
        sync=sync_service,
        jobs=job_manager,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        seeded = db.seed_admin_if_empty(
            username=cfg.admin_username,
            email=cfg.admin_email,
            password=cfg.admin_password,
        )
        if seeded is not None:
            log.warning(
                "Đã khởi tạo tài khoản Admin mặc định: username=%s (hãy đổi mật khẩu sau khi đăng nhập)",
                seeded["username"],
            )
        db.seed_default_workers_if_empty(
            cfg.resolved_worker_urls,
            default_api_key=cfg.worker_api_key,
        )
        db.mark_stale_jobs_failed()
        try:
            count = sync_service.sync_presets()
            log.info(
                "Đã đồng bộ %d giọng preset từ cụm TTS worker (%d node)",
                count,
                len(worker_pool.get_enabled_nodes()),
            )
        except WorkerError as exc:
            log.warning(
                "Chưa đồng bộ được giọng preset lúc khởi động (%s) — sẽ thử lại tự động.", exc
            )
        yield
        db.close()

    app = FastAPI(
        title="Voice Lab Studio API",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.studio = ctx

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(api_keys.router)
    app.include_router(voices.router)
    app.include_router(tts.router)
    app.include_router(jobs.router)
    app.include_router(history.router)
    app.include_router(admin.router)

    @app.get("/api/health")
    def studio_health() -> dict[str, Any]:
        return {"status": "ok", "service": "voice-lab-studio", "version": __version__}

    @app.get("/api/worker/health")
    def worker_health(
        _user: dict[str, Any] = Depends(get_current_user),
        studio_ctx: StudioContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return studio_ctx.worker.health()

    _mount_frontend(app, cfg.web_dist_dir)
    return app


def _mount_frontend(app: FastAPI, dist_dir: Path) -> None:
    index_html = dist_dir / "index.html"
    if not index_html.is_file():
        return
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="studio-assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint không tồn tại.")
        candidate = (dist_dir / full_path).resolve()
        if full_path and candidate.is_file() and dist_dir.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index_html)
