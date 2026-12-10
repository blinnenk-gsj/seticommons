"""Locks that let several server processes share one database (uvicorn --workers N).

startup_lock() makes table creation, seeding and signing-key creation run one process at a time.
try_maintenance_lock() lets exactly one process run a maintenance pass; the others skip it.
On one machine a file lock in the data directory does this; on Postgres an advisory lock also covers
processes on other machines."""
from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from typing import Iterator

from sqlalchemy import text

STARTUP_KEY = 7_316_001
MAINTENANCE_KEY = 7_316_002


class FileLock:
    """An exclusive lock on a file, released automatically if the process dies."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._f = None

    def acquire(self, blocking: bool = True, timeout_s: float = 300.0) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._f = f
                return True
            except OSError:
                if not blocking or time.monotonic() > deadline:
                    f.close()
                    return False
                time.sleep(0.05)

    def release(self) -> None:
        f, self._f = self._f, None
        if f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


def _is_postgres(engine) -> bool:
    return engine.dialect.name == "postgresql"


@contextlib.contextmanager
def startup_lock(data_dir: Path, engine) -> Iterator[None]:
    fl = FileLock(Path(data_dir) / "startup.lock")
    fl.acquire(blocking=True)
    conn = None
    try:
        if _is_postgres(engine):
            conn = engine.connect()
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": STARTUP_KEY})
        yield
    finally:
        if conn is not None:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": STARTUP_KEY})
            finally:
                conn.close()
        fl.release()


@contextlib.contextmanager
def try_maintenance_lock(data_dir: Path, engine) -> Iterator[bool]:
    """Yields True in the one process that got the lock, False in the others."""
    fl = FileLock(Path(data_dir) / "maintenance.lock")
    if not fl.acquire(blocking=False):
        yield False
        return
    conn = None
    try:
        if _is_postgres(engine):
            conn = engine.connect()
            got = bool(conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": MAINTENANCE_KEY}))
            if not got:
                yield False
                return
        yield True
    finally:
        if conn is not None:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MAINTENANCE_KEY})
            except Exception:  # noqa: BLE001 - closing the connection releases it anyway
                pass
            conn.close()
        fl.release()
