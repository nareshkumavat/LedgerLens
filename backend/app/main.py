"""FastAPI application factory for the local-first LedgerLens backend.

Run from the project root:
    .venv-backend/Scripts/python.exe -m uvicorn app.main:create_app --factory \
        --app-dir backend --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import documents, findings, health, jobs, overview, reports, transactions
from app.config import Settings
from app.database import create_db_engine, create_session_factory, init_db
from app.errors import AppError
from app.services.jobs import recover_stale_jobs
from app.services.storage import Storage


class SPAStaticFiles(StaticFiles):
    """Serve the built local frontend and fall back to index.html for app routes.

    Unknown /api paths keep returning a normal 404. Missing asset files also keep
    returning 404, so a broken script path is visible instead of returning HTML.
    """

    async def get_response(self, path: str, scope):
        normalised = path.replace("\\", "/").lstrip("/")
        if normalised == "api" or normalised.startswith("api/"):
            return await super().get_response(path, scope)
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            last = normalised.rsplit("/", 1)[-1]
            if "." in last:
                raise
            return await super().get_response("index.html", scope)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.ensure_directories()

    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    # Fail leftover queued/running jobs before the app accepts new requests.
    # Assumes one backend instance per SQLite database file; a second instance
    # sharing the same database would treat active jobs as interrupted.
    recover_stale_jobs(session_factory)

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description="Local-first three-way document reconciliation backend. Documents stay on this computer.",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.storage = Storage(settings)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    app.include_router(health.router)
    app.include_router(documents.router)
    app.include_router(jobs.router)
    app.include_router(transactions.router)
    app.include_router(findings.router)
    app.include_router(overview.router)
    app.include_router(reports.router)

    # Serve the local React production build from FastAPI when it exists.
    # API routes are registered first so /api/* is never shadowed.
    dist_dir = Path(settings.frontend_dist)
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        app.mount("/", SPAStaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app
