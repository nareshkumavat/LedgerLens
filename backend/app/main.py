"""FastAPI application factory for the local-first LedgerLens backend.

Recommended local-only launcher:
    .venv-backend/Scripts/python.exe backend/run_local.py
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import documents, findings, health, jobs, overview, reports, transactions
from app.config import Settings
from app.database import create_db_engine, create_session_factory, init_db
from app.errors import AppError
from app.services.jobs import recover_stale_jobs
from app.services.storage import Storage

logger = logging.getLogger(__name__)

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_PORT_RE = re.compile(r"^[0-9]{1,5}$", re.ASCII)
_ORIGIN_RE = re.compile(
    r"^(http|https)://(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?$",
    re.ASCII,
)
_HOST_IPV6_RE = re.compile(r"^\[([0-9A-Fa-f:]+)\](?::([0-9]{1,5}))?$", re.ASCII)
_HOST_NAME_RE = re.compile(r"^([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?$", re.ASCII)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)


def _header_values(scope: Scope, name: bytes) -> list[str]:
    target = name.lower()
    return [
        val.decode("latin-1")
        for key, val in scope.get("headers", ())
        if key.lower() == target
    ]


def _parse_port_strict(raw: str | None, default: int | None = None) -> int | None:
    if raw is None:
        return default
    if not _PORT_RE.fullmatch(raw):
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


def _parse_host_header(host_header: str) -> tuple[str, int | None] | None:
    """Strictly parse a Host header into (lowercased_hostname, port_or_none)."""
    value = host_header.strip(" \t")
    if not value or any(ord(ch) < 33 or ord(ch) > 126 for ch in value):
        return None
    if any(ch in value for ch in (",", "@", "/", "\\", "?", "#", "%")):
        return None
    match = _HOST_IPV6_RE.fullmatch(value)
    if match:
        host_raw, port_raw = match.group(1), match.group(2)
        try:
            addr = ipaddress.IPv6Address(host_raw)
        except ValueError:
            return None
        port = _parse_port_strict(port_raw)
        if port_raw is not None and port is None:
            return None
        return addr.compressed.lower(), port
    match = _HOST_NAME_RE.fullmatch(value)
    if not match:
        return None
    host_raw, port_raw = match.group(1), match.group(2)
    port = _parse_port_strict(port_raw)
    if port_raw is not None and port is None:
        return None
    return host_raw.lower(), port


def _parse_origin_strict(origin_header: str) -> tuple[str, str, int] | None:
    """Strictly parse a serialized Origin (scheme://host[:port]) with no path/query/userinfo."""
    value = origin_header.strip(" \t")
    if not value or value.lower() == "null":
        return None
    match = _ORIGIN_RE.fullmatch(value)
    if not match:
        return None
    scheme = match.group(1).lower()
    host_raw = match.group(2)
    port_raw = match.group(3)
    if host_raw.startswith("[") and host_raw.endswith("]"):
        try:
            hostname = ipaddress.IPv6Address(host_raw[1:-1]).compressed.lower()
        except ValueError:
            return None
    else:
        hostname = host_raw.lower()
    port = _parse_port_strict(port_raw, _DEFAULT_PORTS[scheme])
    if port is None:
        return None
    return scheme, hostname, port


def _client_is_loopback(scope: Scope, *, allow_test_client: bool) -> bool:
    client = scope.get("client")
    if not client or not isinstance(client[0], str):
        return allow_test_client
    host = client[0].strip()
    if allow_test_client and host == "testclient":
        return True
    if "%" in host:
        host = host.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def _ensure_security_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    present = {key.lower() for key, _ in headers}
    result = list(headers)
    for key, value in _SECURITY_HEADERS:
        if key not in present:
            result.append((key, value))
    return result


async def _send_json_error(
    send: Send,
    status_code: int,
    code: str,
    message: str,
) -> None:
    body = json.dumps({"error": {"code": code, "message": message}}).encode("utf-8")
    headers = _ensure_security_headers(
        [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ]
    )
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class LocalSecurityMiddleware:
    """Outer pure ASGI middleware enforcing loopback client, Host/Origin, and response headers.

    Wrapped outside ServerErrorMiddleware so 400/403/500 responses all receive
    consistent security headers without buffering response bodies.
    """

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.allow_test_client = settings.allow_test_client
        self.require_origin_for_mutations = settings.require_origin_for_mutations
        hosts = {host.lower() for host in settings.allowed_hosts}
        if self.allow_test_client:
            hosts.add("testserver")
        self.allowed_hosts = hosts

        origins: set[tuple[str, str, int]] = set()
        for raw in settings.allowed_origins:
            parsed = _parse_origin_strict(raw)
            if parsed is not None:
                origins.add(parsed)
        if self.allow_test_client:
            origins.add(("http", "testserver", 80))
        self.allowed_origins = origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if not _client_is_loopback(scope, allow_test_client=self.allow_test_client):
            await _send_json_error(
                send,
                403,
                "non_local_client",
                "Only local loopback clients are allowed.",
            )
            return

        host_headers = _header_values(scope, b"host")
        if len(host_headers) != 1:
            await _send_json_error(
                send,
                400,
                "invalid_host",
                "Requests must include exactly one valid local Host header.",
            )
            return
        parsed_host = _parse_host_header(host_headers[0])
        if parsed_host is None or parsed_host[0] not in self.allowed_hosts:
            await _send_json_error(
                send,
                400,
                "invalid_host",
                "Requests must use a local host address.",
            )
            return

        method = str(scope.get("method", "")).upper()
        if method in _STATE_CHANGING_METHODS:
            fetch_sites = [v.strip().lower() for v in _header_values(scope, b"sec-fetch-site")]
            if "cross-site" in fetch_sites:
                await _send_json_error(
                    send,
                    403,
                    "untrusted_origin",
                    "Cross-origin state-changing requests are not allowed.",
                )
                return
            origin_headers = _header_values(scope, b"origin")
            if len(origin_headers) == 0:
                if self.require_origin_for_mutations:
                    await _send_json_error(
                        send,
                        403,
                        "missing_origin",
                        "State-changing requests must include a trusted Origin header.",
                    )
                    return
            elif len(origin_headers) > 1:
                await _send_json_error(
                    send,
                    403,
                    "untrusted_origin",
                    "Multiple Origin headers are not allowed.",
                )
                return
            else:
                parsed_origin = _parse_origin_strict(origin_headers[0])
                scheme = str(scope.get("scheme", "http")).lower()
                req_host, req_port = parsed_host
                same_origin = (scheme, req_host, req_port if req_port is not None else _DEFAULT_PORTS.get(scheme, 80))
                if parsed_origin is None or (
                    parsed_origin != same_origin and parsed_origin not in self.allowed_origins
                ):
                    await _send_json_error(
                        send,
                        403,
                        "untrusted_origin",
                        "Cross-origin state-changing requests are not allowed.",
                    )
                    return

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = _ensure_security_headers(list(message.get("headers") or ()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            logger.exception(
                "Unhandled error during %s %s",
                method,
                scope.get("path", ""),
            )
            if not response_started:
                await _send_json_error(
                    send,
                    500,
                    "internal_error",
                    "An unexpected internal error occurred.",
                )
            else:
                raise


class _SecureFastAPI(FastAPI):
    """FastAPI subclass that wraps LocalSecurityMiddleware outside ServerErrorMiddleware."""

    def build_middleware_stack(self) -> ASGIApp:
        stack = super().build_middleware_stack()
        settings: Settings | None = getattr(self.state, "settings", None)
        if settings is None:
            return stack
        return LocalSecurityMiddleware(stack, settings)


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

    app = _SecureFastAPI(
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

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled error during %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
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
