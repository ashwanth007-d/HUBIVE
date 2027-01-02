"""Standalone local FastAPI app factory for HUBIVE (SQLite + JWT + OpenRouter).

Usage:
    uvicorn backend.local_app:app --host 127.0.0.1 --port 8000
(or `uvicorn server:app --host 127.0.0.1 --port 8000` when JOB_QUEUE_BACKEND=sqlite).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, sessionmaker

from backend.auth import get_client_ip
from backend.auth_routes import router as auth_router
from backend.backup import SQLiteBackupScheduler
from backend.config import settings
from backend.db import SessionLocal, get_db, init_db
from backend.engine_adapter import create_engine_job_processor
from backend.job_queue import JobProcessorFn, SQLiteJobQueue
from backend.local_routes import router as local_router
from backend.models import BannedIP
from backend.worker_runner import LocalJobWorker


def create_local_app(
    *,
    session_factory: Optional[sessionmaker[Session]] = None,
    start_embedded_worker: Optional[bool] = None,
    engine_processor: Optional[JobProcessorFn] = None,
    cors_origins: Optional[list[str]] = None,
    security_headers_enabled: Optional[bool] = None,
    hsts_enabled: Optional[bool] = None,
    https_redirect_enabled: Optional[bool] = None,
    trusted_hosts: Optional[list[str]] = None,
    api_docs_enabled: Optional[bool] = None,
) -> FastAPI:
    active_factory = session_factory or SessionLocal
    use_worker = settings.embedded_worker if start_embedded_worker is None else start_embedded_worker
    use_sec_headers = settings.security_headers_enabled if security_headers_enabled is None else security_headers_enabled
    use_hsts = settings.hsts_enabled if hsts_enabled is None else hsts_enabled
    use_https_redirect = settings.https_redirect_enabled if https_redirect_enabled is None else https_redirect_enabled
    use_docs = settings.api_docs_enabled if api_docs_enabled is None else api_docs_enabled
    raw_hosts = settings.trusted_hosts if trusted_hosts is None else tuple(trusted_hosts)
    active_trusted_hosts = [h.strip() for h in raw_hosts if h and h.strip() and h.strip() != "*"]

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        if session_factory is None:
            init_db()
        worker_instance: Optional[LocalJobWorker] = None
        backup_scheduler: Optional[SQLiteBackupScheduler] = None
        if session_factory is None and settings.is_sqlite and settings.backup_enabled:
            backup_scheduler = SQLiteBackupScheduler()
            backup_scheduler.start()
        if use_worker and settings.job_queue_backend == "sqlite":
            processor = engine_processor or create_engine_job_processor(session_factory=active_factory)
            worker_instance = LocalJobWorker(app_instance.state.job_queue, processor=processor)
            worker_instance.start_in_background()
        try:
            yield
        finally:
            if worker_instance is not None:
                worker_instance.stop(timeout=10.0)
            if backup_scheduler is not None:
                backup_scheduler.stop(timeout=5.0)

    app_instance = FastAPI(
        title="HUBIVE Local API",
        lifespan=lifespan,
        docs_url="/docs" if use_docs else None,
        redoc_url="/redoc" if use_docs else None,
        openapi_url="/openapi.json" if use_docs else None,
    )
    app_instance.state.job_queue = SQLiteJobQueue(active_factory)

    if session_factory is not None:
        def _override_get_db():
            db = active_factory()
            try:
                yield db
            finally:
                db.close()

        app_instance.dependency_overrides[get_db] = _override_get_db

    @app_instance.middleware("http")
    async def sqlite_ip_ban_middleware(request: Request, call_next: Any):
        ip = get_client_ip(request)
        if ip and ip not in ("unknown", "127.0.0.1", "::1"):
            try:
                with active_factory() as db:
                    if db.get(BannedIP, ip) is not None:
                        return JSONResponse(status_code=403, content={"detail": "Access denied."})
            except Exception:
                pass
        return await call_next(request)

    @app_instance.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any):
        response = await call_next(request)
        if use_sec_headers:
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if use_hsts:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    if use_https_redirect:
        app_instance.add_middleware(HTTPSRedirectMiddleware)

    if active_trusted_hosts:
        app_instance.add_middleware(TrustedHostMiddleware, allowed_hosts=active_trusted_hosts)

    app_instance.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins is not None else settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app_instance.include_router(auth_router)
    app_instance.include_router(local_router)
    return app_instance


app = create_local_app()
