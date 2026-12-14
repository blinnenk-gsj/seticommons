"""Conditional reads for public resources. No credential, lease or private response is stored."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from threading import BoundedSemaphore, Lock

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session


# Whole-catalogue builds (the exports, a version's zip, the sitemap) each hold tens of megabytes for seconds, and
# anyone may ask for them. A few at a time per process; the rest are told to come back, as a busy desk does.
HEAVY_AT_ONCE = 2
_heavy = BoundedSemaphore(HEAVY_AT_ONCE)


@contextmanager
def heavy():
    if not _heavy.acquire(blocking=False):
        from .security import retry_spread
        retry = retry_spread(2, 8)
        raise HTTPException(503, detail={"error": "busy", "retry_after_s": retry,
                                         "hint": "This download is being built for others. Wait retry_after_s "
                                                 "seconds and try again."},
                            headers={"Retry-After": str(retry)})
    try:
        yield
    finally:
        _heavy.release()


def _matches(request: Request, tag: str) -> bool:
    return any(item.strip().removeprefix("W/") in ("*", f'"{tag}"')
               for value in request.headers.getlist("if-none-match") for item in value.split(","))


def conditional(request: Request, response: Response, tag: str | None = None) -> Response:
    # Weak validators survive gzip/zstd at the reverse proxy. Always revalidate.
    tag = tag or sha256(response.body).hexdigest()
    headers = {"ETag": f'W/"{tag}"', "Cache-Control": "private, no-cache"}
    if _matches(request, tag):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response


def _snapshot(db: Session):
    """Only on a new, read-only request. A commit anywhere may cause a harmless extra miss."""
    if db.in_transaction():
        return None
    engine = db.get_bind()
    if engine.dialect.name == "postgresql" and (engine.dialect.server_version_info or ()) >= (13,):
        conn = db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        # Include in-progress transaction IDs, not just a high watermark: commits may be out of order.
        return engine, conn.exec_driver_sql("SELECT pg_current_snapshot()::text").scalar_one()
    if engine.dialect.name == "sqlite":
        conn = db.connection()
        raw = conn.connection.driver_connection
        if raw.in_transaction:
            return None
        conn.exec_driver_sql("BEGIN")
        # data_version only compares on one physical connection and excludes its own writes.
        token = conn.info.setdefault("read_connection", object())
        return token, conn.exec_driver_sql("PRAGMA data_version").scalar_one(), raw.total_changes
    return None


class GraphCache:
    """Two slots per app, one per full-catalogue encoding. Never retain arbitrary filters."""
    def __init__(self):
        self.locks = (Lock(), Lock())
        self.entries = [None, None]

    def serve(self, request, db, area, compact, build):
        if area:
            return conditional(request, JSONResponse(build()))
        with self.locks[compact]:
            key = _snapshot(db)
            entry = self.entries[compact]
            if key is None or entry is None or key != entry[0]:
                body = JSONResponse(build()).body
                entry = key, body, sha256(body).hexdigest()
                if key is not None and len(body) <= 8 * 1024 * 1024:
                    self.entries[compact] = entry
        return conditional(request, Response(entry[1], media_type="application/json"), entry[2])


class ExportValidators:
    """Remember only hashes for the six fixed public exports. Never retain a report body."""
    def __init__(self):
        self.entries = {}

    def serve(self, request, db, what):
        from .config import settings
        from .export import public_export_bytes

        snapshot = _snapshot(db)
        key = (settings.base_url, snapshot)
        entry = self.entries.get(what)
        if snapshot is not None and entry and entry[0] == key and _matches(request, entry[1]):
            return conditional(request, Response(), entry[1])
        with heavy():
            body = public_export_bytes(db, what)
        # The timestamp describes the download, not a change to the records. Keep it in
        # every fresh body, but exclude just this fixed top-level field from the weak tag.
        if what == "all":
            start = body.index(b',"exported_at":')
            end = body.index(b',"license":', start)
            digest = sha256(body[:start])
            digest.update(memoryview(body)[end:])
            tag = digest.hexdigest()
        else:
            tag = sha256(body).hexdigest()
        if snapshot is not None:
            self.entries[what] = (key, tag)
        return conditional(request, Response(body, media_type="application/json"), tag)
