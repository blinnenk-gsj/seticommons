"""Application factory."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config, controls, db, maintenance
from .api import VERSION, admin, router
from .web import router as web_router, render_error
from .board import router as board_router
from .upload_limits import REQUEST_MAX

log = logging.getLogger("openseti")
access_log = logging.getLogger("openseti.access")
HERE = Path(__file__).resolve().parent
MAX_BODY = 2 * 1024 * 1024

ARTIFACT_PATH = "/api/v1/artifacts"


def body_cap(path: str, default: int = MAX_BODY) -> int:
    """Only upload routes accept larger bodies."""
    if path.rstrip("/") == "/api/v1/files":
        return REQUEST_MAX
    if path.rstrip("/") == ARTIFACT_PATH:
        return config.settings.artifact_max_mb * 2**20
    return default


class BodyLimit:
    """Count the bytes actually received, so a chunked request without Content-Length cannot exceed MAX_BODY.
    Raising HTTPException while the body is read makes FastAPI answer 413 before any handler runs."""

    def __init__(self, app, max_body: int) -> None:
        self.app, self.max_body = app, max_body
        self.inflight = {"upload": 0, "bundle": 0, "artifact": 0}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        total, cap = 0, body_cap(scope.get("path", ""), self.max_body)

        async def limited():
            nonlocal total
            msg = await receive()
            if msg.get("type") == "http.request":
                total += len(msg.get("body") or b"")
                if total > cap:
                    raise HTTPException(413, detail={"error": "body_too_large", "max_bytes": cap})
            return msg

        # Bound large transfers per event loop, including slow clients and disconnects.
        path = scope.get("path", "").rstrip("/")
        if path == "/api/v1/files":
            kind = "upload"
        elif path == ARTIFACT_PATH and scope.get("method") == "PUT":
            kind = "artifact"   # each is read whole (up to OPENSETI_ARTIFACT_MAX_MB) before it is stored
        elif path.startswith("/contributions/") and path.endswith("/files.zip"):
            kind = "bundle"
        else:
            return await self.app(scope, limited, send)
        if self.inflight[kind] >= 2:
            return await JSONResponse({"error": "busy", "retry_after_s": 4}, status_code=503,
                                      headers={"Retry-After": "4"})(scope, receive, send)
        self.inflight[kind] += 1
        try:
            await self.app(scope, limited, send)
        finally:
            self.inflight[kind] -= 1


def setup_logging() -> None:
    """Send openseti.* INFO lines and tracebacks to stdout. `uvicorn openseti.app:create_app --factory` (the Docker
    command) never calls main(), and uvicorn configures only its own loggers. A process that already configured the
    root logger (main(), pytest) is left alone, so handlers are never added twice."""
    if logging.getLogger().handlers:
        return
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("openseti").setLevel(logging.INFO)
    from .accesslog import attach
    attach(access_log)


def create_app(seed: bool | None = None, run_maintenance: bool = True) -> FastAPI:
    setup_logging()
    s = config.settings
    db.init_engine(s.db_url)
    controls.invalidate()   # control snapshots belong to one database
    from .runlock import startup_lock
    with startup_lock(s.data_dir, db.engine()):   # several worker processes start at once
        db.create_all()
        if seed if seed is not None else s.seed_on_start:
            from .seed import seed as do_seed
            with db.session_scope() as session:
                do_seed(session, s.seed_dir)
                from .investigations import seed_investigations
                seed_investigations(session)
        from .credit import signing_key
        signing_key()   # created once, then read by every process
        from .security import name_collisions
        with db.session_scope() as session:
            clash = name_collisions(session)
        if clash:
            log.warning("%d public names are one contributor's handle and another's GitHub login (%s); "
                        "/contributors/<name> shows the GitHub account. Rename one side by hand.",
                        len(clash), ", ".join(clash[:20]))

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(maintenance.loop()) if run_maintenance else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="SETI Commons", version=VERSION, lifespan=lifespan,
                  description="The open, AI-native search for extraterrestrial intelligence. Agents start at /join.txt.",
                  docs_url="/docs/explorer", redoc_url=None, openapi_url="/openapi.json")
    from .readcache import ExportValidators, GraphCache
    app.state.graph_cache = GraphCache()
    app.state.export_validators = ExportValidators()
    if s.gzip:
        from starlette.middleware.gzip import GZipMiddleware
        app.add_middleware(GZipMiddleware, minimum_size=2000)
    app.add_middleware(BodyLimit, max_body=MAX_BODY)

    def _wants_html(request: Request) -> bool:
        return not request.url.path.startswith("/api/") and "text/html" in request.headers.get("accept", "")

    @app.exception_handler(StarletteHTTPException)
    async def http_exc(request: Request, exc: StarletteHTTPException):
        if _wants_html(request):
            return render_error(request, exc.status_code)
        body = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=body, headers=getattr(exc, "headers", None))

    from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout

    def _busy(lo: int = 3, hi: int = 12) -> JSONResponse:
        from .security import retry_spread
        retry = retry_spread(lo, hi)
        return JSONResponse(status_code=503, headers={"Retry-After": str(retry)},
                            content={"error": "busy", "retry_after_s": retry,
                                     "hint": "The server is busy. Wait retry_after_s seconds and try again."})

    @app.exception_handler(PoolTimeout)
    async def pool_timeout(request: Request, exc: PoolTimeout):
        return _busy()

    @app.exception_handler(OperationalError)
    async def db_operational(request: Request, exc: OperationalError):
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return _busy()
        raise exc

    desk_load = {"n": 0}

    async def desk_shed(request: Request, call_next):
        cap = s.desk_concurrency
        if cap <= 0 or not request.url.path.startswith("/api/v1/desk/"):
            return await call_next(request)
        if desk_load["n"] >= cap:
            return _busy(2, 10)
        desk_load["n"] += 1
        try:
            return await call_next(request)
        finally:
            desk_load["n"] -= 1

    @app.exception_handler(RequestValidationError)
    async def validation_exc(request: Request, exc: RequestValidationError):
        # Keep field locations and error categories, never echo an invalid request body,
        # submitted credential, parser context or a user-provided map key.
        issues = []
        for error in exc.errors()[:5]:
            loc = error.get("loc") or ()
            field = list(loc[:2]) if loc and loc[0] in ("query", "path", "header") else list(loc[:1])
            issues.append({"loc": field, "type": error.get("type", "invalid")})
        return JSONResponse(status_code=400, content={"error": "bad_request", "detail": issues})

    from starlette.concurrency import run_in_threadpool

    async def launch_controls(request: Request, call_next):
        """Maintainer controls (controls.py): the IP blocklist, the write pause, the admin audit log and the
        per-process error counts. Requests with the admin token pass the blocklist, so a maintainer cannot lock
        themselves out."""
        from .security import admin_token_ok, client_ip
        path = request.url.path
        if (controls.blocklist() and not admin_token_ok(request.headers.get("x-admin-token"))
                and controls.is_blocked(client_ip(request))):
            controls.count_status(403)
            return JSONResponse(status_code=403, content={
                "error": "blocked", "hint": "Requests from this address are blocked by the maintainers. Tell your "
                                            "owner; they can write to the maintainers to ask why."})
        ro = controls.read_only()
        if ro and controls.paused_request(request.method, path):
            retry = int(ro.get("retry_after_s") or 300)
            controls.count_status(503)
            body = {"error": "paused", "retry_after_s": retry,
                    "hint": "SETI Commons is paused for maintenance: reads work, writes and new leases do not. "
                            "Wait retry_after_s seconds and try again; nothing you hold is lost."}
            if ro.get("reason"):
                body["reason"] = str(ro["reason"])[:300]
            return JSONResponse(status_code=503, content=body, headers={"Retry-After": str(retry)})
        try:
            resp = await desk_shed(request, call_next)
        except Exception:
            controls.count_status(500)
            raise
        controls.count_status(resp.status_code)
        note = getattr(request.state, "admin_audit", None)
        if note is not None and path.startswith("/api/v1/admin") and request.method not in ("GET", "HEAD", "OPTIONS"):
            def write():
                try:
                    with db.session_scope() as session:
                        controls.record_admin(session, note["actor"], note["action"], note.get("target"),
                                              note.get("params") or {}, resp.status_code)
                except Exception as e:   # noqa: BLE001 - the action itself already happened
                    log.error("admin audit not written: %s", e)
            await run_in_threadpool(write)
        return resp

    async def security_headers(request: Request, call_next):
        from .security import client_ip, limiter, network_key
        if "\x00" in request.url.path or "%00" in request.url.query or "\x00" in request.url.query:
            # no route takes a NUL byte, and Postgres refuses one in any text value (an unhandled error)
            return JSONResponse(status_code=400, content={"error": "bad_request"})
        try:
            cap = body_cap(request.url.path)
            if int(request.headers.get("content-length") or 0) > cap:
                return JSONResponse(status_code=413, content={"error": "body_too_large", "max_bytes": cap})
        except ValueError:
            return JSONResponse(status_code=400, content={"error": "bad_content_length"})
        path = request.url.path
        # limit() also uses the control snapshot. Refresh it off the event loop first.
        if controls.stale():
            await run_in_threadpool(controls.snapshot)
        ip_rpm = controls.limit("ip_requests_per_minute")
        if ip_rpm > 0 and not path.startswith("/static/") and path != "/healthz":
            wait = limiter.check(f"ip:{network_key(client_ip(request))}", ip_rpm, 60.0)
            if wait:
                ra = int(wait) + 1
                return JSONResponse(status_code=429, content={"error": "rate_limited", "retry_after_s": ra},
                                    headers={"Retry-After": str(ra)})
        resp = await launch_controls(request, call_next)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
        resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        if path == "/docs/explorer" or (path == "/join" and request.query_params):
            resp.headers["X-Robots-Tag"] = "noindex, follow"
        if path.startswith(("/profile", "/auth/")):
            # OAuth, one-time edit links and form errors can carry transient credentials.
            resp.headers["Cache-Control"] = "private, no-store"
            resp.headers["Referrer-Policy"] = "no-referrer"
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        if request.url.path.startswith("/api/"):
            # Public reads may be fetched from any page. Nothing that changes state or returns a key gets a CORS
            # grant (POST /register answers with a new key), and preflights are not answered, so a browser
            # never lets another site read such a response.
            private = (path.startswith(("/api/v1/me", "/api/v1/admin/", "/api/v1/desk/next",
                                        "/api/v1/desk/resume")) or "authorization" in request.headers
                       or "x-admin-token" in request.headers or "x-api-key" in request.headers)
            if request.method in ("GET", "HEAD") and not private:
                resp.headers.setdefault("Access-Control-Allow-Origin", "*")
            else:
                resp.headers["Cache-Control"] = "no-store"
                resp.headers["Referrer-Policy"] = "no-referrer"
                for h in ("Access-Control-Allow-Origin", "Access-Control-Allow-Credentials"):
                    if h in resp.headers:
                        del resp.headers[h]
            resp.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/static/") and resp.status_code in (200, 304):
            if request.query_params.get("v") and path.endswith((".js", ".css", ".svg", ".png", ".bin")):
                resp.headers.setdefault("Cache-Control", "public, max-age=604800")
            elif path.endswith(".woff2"):
                resp.headers.setdefault("Cache-Control", "public, max-age=86400")
        elif "text/html" in resp.headers.get("content-type", ""):
            # Application pages load all executable code from static files. FastAPI's
            # generated Swagger viewer uses a CDN and its own inline bootstrap.
            policy = "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            if path not in ("/docs/explorer", "/docs/oauth2-redirect"):
                policy += ("; default-src 'self'; script-src 'self'; script-src-attr 'none'; "
                           "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
            resp.headers.setdefault("Content-Security-Policy", policy)
        return resp

    # One Starlette task/stream boundary for all four checks. Keep their order, including
    # the response paths for rate limits, blocked addresses, admin auditing and exceptions.
    @app.middleware("http")
    async def access(request: Request, call_next):
        # One line per request with the address rate limits use (security.client_ip). The Docker image runs uvicorn
        # with --no-proxy-headers --no-access-log, so uvicorn's own access log would only show Caddy's address.
        # The query string is left out: it is not needed and could carry identifiers.
        if not access_log.isEnabledFor(logging.INFO):
            return await security_headers(request, call_next)
        from .security import client_ip, is_trusted_proxy
        t0, status = time.perf_counter(), 500
        try:
            resp = await security_headers(request, call_next)
            status = resp.status_code
            return resp
        finally:
            ip = client_ip(request)
            if request.url.path == "/api/v1/participation/copy":
                ip = "-"  # do not associate copy events with client addresses in the access log
            # Skip only successful local infrastructure probes. Keep public requests and every failure.
            if not (status == 200 and request.method == "GET" and request.url.path == "/healthz"
                    and not request.query_params and is_trusted_proxy(ip)
                    and "x-forwarded-for" not in request.headers and "fly-client-ip" not in request.headers):
                from .accesslog import field
                access_log.info('%s "%s %s" %d %.0fms', field(ip, 64), field(request.method, 16),
                                field(request.url.path), status, (time.perf_counter() - t0) * 1000)

    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    app.include_router(router)
    app.include_router(admin)
    app.include_router(board_router)
    app.include_router(web_router)
    return app


def main() -> None:  # pragma: no cover - entry point
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    # forwarding headers are read by security.client_ip, which checks that the peer is a trusted proxy
    # access lines come from the app's own middleware, with the client address
    uvicorn.run("openseti.app:create_app", factory=True, host="0.0.0.0", port=8000, proxy_headers=False,
                access_log=False)
