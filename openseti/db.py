"""Database engine and session handling."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def init_engine(url: str) -> Engine:
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    if ":memory:" not in url and url != "sqlite://":
        from . import config
        # Reuse the hot SQLite connection (statement cache and connection-local data_version).
        if url.startswith("sqlite"):
            kwargs["pool_use_lifo"] = True
        kwargs.update(pool_size=max(1, config.settings.db_pool), max_overflow=10,
                      pool_timeout=max(1, config.settings.db_pool_timeout_s))
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _rec):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            if ":memory:" not in url:
                cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def engine() -> Engine:
    assert _engine is not None, "init_engine() not called"
    return _engine


def create_all() -> None:
    from . import models  # noqa: F401  (register tables)
    Base.metadata.create_all(engine())
    add_missing_columns()
    add_missing_indexes()


def add_missing_columns() -> list[str]:
    """Additive schema migration: add columns that exist in the models but not yet in the database.

    New columns are added as nullable with no server default; code treats NULL like the Python default."""
    from sqlalchemy import inspect, text
    eng = engine()
    insp = inspect(eng)
    added = []
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            cols = {c["name"]: c for c in insp.get_columns(table.name)}
            have = set(cols)
            for col in table.columns:
                if col.name in have:
                    # Postgres enforces VARCHAR lengths (SQLite does not): widen columns the models widened
                    old = getattr(cols[col.name]["type"], "length", None)
                    new = getattr(col.type, "length", None)
                    if eng.dialect.name == "postgresql" and old and new and new > old:
                        conn.execute(text(f'ALTER TABLE {table.name} ALTER COLUMN "{col.name}" TYPE VARCHAR({new})'))
                        added.append(f"{table.name}.{col.name} widened to {new}")
                    continue
                ctype = col.type.compile(dialect=eng.dialect)
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ctype}'))
                added.append(f"{table.name}.{col.name}")
    return added


# indexes added to the models after their tables existed; create_all builds indexes only with a new table
LATE_INDEXES = ("uq_seats_one_held", "ix_problems_updated_id")


def add_missing_indexes() -> list[str]:
    """Additive schema migration: create the LATE_INDEXES an existing database lacks. Each in its own
    transaction; one that cannot be built (say a unique index over rows that break it) is logged and skipped,
    and the code's own checks still apply."""
    import logging
    from sqlalchemy import inspect
    eng = engine()
    insp = inspect(eng)
    added = []
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {i["name"] for i in insp.get_indexes(table.name)}
        for idx in table.indexes:
            if idx.name not in LATE_INDEXES or idx.name in have:
                continue
            try:
                with eng.begin() as conn:
                    idx.create(conn, checkfirst=True)
                added.append(idx.name)
            except Exception as e:   # noqa: BLE001 - never block start-up on an index
                logging.getLogger("openseti.db").warning("index %s not created: %s", idx.name, e)
    return added


def get_session() -> Iterator[Session]:
    assert _SessionLocal is not None
    s = _SessionLocal()
    try:
        yield s
    finally:
        s.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    assert _SessionLocal is not None
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
