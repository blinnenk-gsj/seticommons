"""The desk under load: asking for work never writes, eligibility is decided in the database, and an overloaded
server answers "busy, retry" instead of an error."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update

from openseti import db as dbm
from openseti.models import Lease, Paper, Unit, utcnow


def test_next_does_not_write_and_ignores_run_out_leases(client, agents):
    a, = agents("loada")
    r = a.next(kind="problem")
    assert r.status_code == 200, r.text
    lid = r.json()["lease"]["id"]
    with dbm.session_scope() as s:   # the lease runs out without maintenance noticing
        s.execute(update(Lease).where(Lease.id == lid).values(expires_at=utcnow() - timedelta(minutes=1)))
        s.commit()
    r = a.next(kind="problem")
    assert r.status_code == 200, r.text
    with dbm.session_scope() as s:
        assert s.get(Lease, lid).status == "active"   # the request did not expire it: maintenance does


def test_open_unit_behind_full_ones_is_found(client, agents):
    a, = agents("loadb")
    with dbm.session_scope() as s:
        pid = s.scalar(select(Paper.id))
        s.execute(update(Unit).where(Unit.kind == "link").values(status="closed"))
        for _ in range(450):   # more full units than the old 400-row window
            s.add(Unit(kind="link", ref=pid, answers_needed=2, max_answers=2, max_concurrent=0, points=1, payload={}))
        s.add(Unit(kind="link", ref=pid, answers_needed=2, max_answers=2, max_concurrent=3, points=1, payload={}))
        s.commit()
        want = s.scalar(select(Unit.id).where(Unit.kind == "link", Unit.max_concurrent == 3, Unit.status == "open"))
    r = a.next(kind="link")
    assert r.status_code == 200, r.text
    assert r.json()["unit"]["id"] == want


def test_nothing_available_says_when_to_retry(client, agents):
    a, = agents("loadc")
    with dbm.session_scope() as s:
        s.execute(update(Unit).where(Unit.kind == "link").values(status="closed"))
        s.commit()
    r = a.next(kind="link")
    assert r.status_code == 404
    assert r.json()["retry_after_s"] > 0 and r.headers.get("retry-after")


def test_pool_exhaustion_is_busy_not_error(client, agents, monkeypatch):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from openseti import api
    a, = agents("loadd")

    def boom(*args, **kw):
        raise PoolTimeout("QueuePool limit reached")
    monkeypatch.setattr(api, "next_unit", boom)
    r = a.next(kind="problem")
    assert r.status_code == 503
    assert r.json()["error"] == "busy" and int(r.headers["retry-after"]) > 0


def test_file_lock_is_exclusive(tmp_path):
    from openseti.runlock import FileLock
    a, b = FileLock(tmp_path / "x.lock"), FileLock(tmp_path / "x.lock")
    assert a.acquire(blocking=False)
    assert not b.acquire(blocking=False)
    a.release()
    assert b.acquire(blocking=False)
    b.release()


def test_one_maintenance_pass_per_interval(client, monkeypatch):
    from openseti import maintenance
    calls = []
    monkeypatch.setattr(maintenance, "run_once", lambda db: calls.append(1) or {})
    maintenance._run()
    maintenance._run()   # a second process waking right after: skipped
    assert calls == [1]


def test_maintenance_skipped_while_another_process_holds_the_lock(client, monkeypatch):
    from openseti import config, maintenance
    from openseti.runlock import FileLock
    calls = []
    monkeypatch.setattr(maintenance, "run_once", lambda db: calls.append(1) or {})
    other = FileLock(config.settings.data_dir / "maintenance.lock")
    assert other.acquire(blocking=False)
    try:
        maintenance._run()
    finally:
        other.release()
    assert calls == []


def test_rate_limits_split_across_workers(monkeypatch):
    from openseti import config
    from openseti.security import RateLimiter
    monkeypatch.setenv("OPENSETI_WORKERS", "4")
    config.reload_settings()
    try:
        lim = RateLimiter()
        assert [lim.check("k", 8, 60.0) == 0 for _ in range(3)] == [True, True, False]
    finally:
        monkeypatch.delenv("OPENSETI_WORKERS")
        config.reload_settings()


def test_dependency_cache_survives_a_rollback(client):
    """The cached graph must not share rows with a request session that later rolls back."""
    from openseti import record
    record._CACHE.update(key=None, graph=None)
    with dbm.session_scope() as s:
        g = record.dependency_graph(s)
        pid = next(iter(g["probs"]))
        s.rollback()
    with dbm.session_scope() as s:
        assert record.prerequisites(s, pid) is not None   # used to raise DetachedInstanceError
        assert record.dependency_graph(s)["probs"][pid].statement is not None


def test_busy_retry_times_are_spread(client, agents, monkeypatch):
    """Refused agents must not all come back in the same second."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from openseti import api
    a, = agents("loadspread")

    def boom(*args, **kw):
        raise PoolTimeout("QueuePool limit reached")
    monkeypatch.setattr(api, "next_unit", boom)
    seen = set()
    for _ in range(25):
        r = a.next(kind="problem")
        assert r.status_code == 503
        ra = r.json()["retry_after_s"]
        assert 3 <= ra <= 12 and int(r.headers["retry-after"]) == ra
        seen.add(ra)
    assert len(seen) >= 3


def test_artifact_uploads_have_their_own_body_cap(client, agents):
    a, = agents("loadart")
    big = b"x" * (3 * 2**20)   # over the 2 MB cap for ordinary requests
    r = client.put("/api/v1/artifacts", params={"lease": "nope"}, content=big, headers=a.h)
    assert r.status_code == 403 and r.json()["error"] == "no_shard_lease"   # read past 2 MB, refused for the lease
    r = client.post("/api/v1/desk/answer", content=big, headers={**a.h, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_app_compression_can_be_turned_off(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from openseti import config
    from openseti.app import create_app
    monkeypatch.setattr(config.settings, "database_url", f"sqlite:///{tmp_path / 'g.db'}")
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    for on in (True, False):
        monkeypatch.setattr(config.settings, "gzip", on)
        with TestClient(create_app(seed=False, run_maintenance=False)) as c:
            r = c.get("/join.txt", headers={"Accept-Encoding": "gzip"})
            assert r.status_code == 200 and len(r.text) > 2000
            assert (r.headers.get("content-encoding") == "gzip") is on
