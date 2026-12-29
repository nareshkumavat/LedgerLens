"""FastAPI application factory for the local-first LedgerLens backend.

Run from the project root:
    .venv-backend/Scripts/python.exe -m uvicorn app.main:create_app --factory \
        --app-dir backend --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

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

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _extract_hostname(host_header: str) -> str:
    value = host_header.strip()
    if not value:
        return ""
    if value.startswith("["):
        end = value.find("]")
        return value[1:end].lower() if end > 1 else ""
    if value.count(":") == 1:
        return value.rsplit(":", 1)[0].strip().lower()
    return value.lower()


def _origin_is_allowed(origin_header: str, allowed_hosts: set[str]) -> bool:
    if origin_header.strip().lower() == "null":
        return False
    parsed = urlparse(origin_header.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    return parsed.hostname.lower() in allowed_hosts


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

    allowed_hosts = {host.lower() for host in settings.allowed_hosts}

    @app.middleware("http")
    async def local_security_middleware(request: Request, call_next):
        host_header = request.headers.get("host", "")
        if host_header:
            hostname = _extract_hostname(host_header)
            if hostname not in allowed_hosts:
                return JSONResponse(
                    status_code=400,
                    content={
                        "error": {
                            "code": "invalid_host",
                            "message": "Requests must use a local host address.",
                        }
                    },
                )
        if request.method in _STATE_CHANGING_METHODS:
            origin = request.headers.get("origin")
            if origin is not None and not _origin_is_allowed(origin, allowed_hosts):
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "untrusted_origin",
                            "message": "Cross-origin state-changing requests are not allowed.",
                        }
                    },
                )
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected internal error occurred.",
                }
            },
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
