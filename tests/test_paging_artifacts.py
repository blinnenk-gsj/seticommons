"""Paper listings page in the database, every page is rate limited per IP, and concurrent uploads of the same
artifact cannot corrupt the stored file."""
from __future__ import annotations

import hashlib
import threading

from sqlalchemy import event, select

from openseti import db as dbm
from openseti.models import Paper


def _matching(area=None):
    with dbm.session_scope() as s:
        rows = s.scalars(select(Paper).where(Paper.status == "verified")).all()
        return sorted(p.id for p in rows if area is None or area in (p.areas or []))


def _many_papers(n=300):
    with dbm.session_scope() as s:
        for i in range(n):
            s.add(Paper(id=f"bulk{i:04d}", title=f"Bulk paper {i}", year=1960 + i % 60, status="verified",
                        areas=["radio"] if i % 3 == 0 else ["optical-ir"]))
        s.commit()


def test_api_paper_listing_pages_in_sql(client):
    _many_papers()
    area = "radio"
    want = _matching(area)
    assert want, "seed should have radio papers"
    r = client.get("/api/v1/papers", params={"area": area, "limit": 5})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["total"] == len(want) and len(d["items"]) == min(5, len(want))
    ids = [i["id"] for i in d["items"]]
    assert set(ids) <= set(want)
    page2 = client.get("/api/v1/papers", params={"area": area, "limit": 5, "offset": 5}).json()
    assert not set(ids) & {i["id"] for i in page2["items"]}
    assert client.get("/api/v1/papers", params={"area": "nope"}).status_code == 400


def test_paper_listing_fetches_only_one_page(client):
    """Count the Paper rows the ORM builds for one request: a page, not the corpus."""
    _many_papers()
    built = []

    def on_load(target, context):
        built.append(target.id)
    event.listen(Paper, "load", on_load)
    try:
        r = client.get("/papers")
        assert r.status_code == 200
        n_html = len(built)
        built.clear()
        r = client.get("/api/v1/papers", params={"limit": 10})
        assert r.status_code == 200
        n_api = len(built)
    finally:
        event.remove(Paper, "load", on_load)
    assert len(_matching()) > 200
    assert n_html <= 60 and n_api <= 10


def test_html_pages_are_rate_limited(client, monkeypatch):
    from openseti import config
    from openseti.security import limiter
    monkeypatch.setattr(config.settings, "ip_requests_per_minute", 3)
    limiter.reset()
    codes = [client.get("/papers").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and 429 in codes[3:]
    assert client.get("/healthz").status_code == 200   # never limited
    limiter.reset()


def test_concurrent_same_artifact_uploads_stay_intact(client):
    from openseti import pipelines as pls
    data = bytes(range(256)) * 40000   # about 10 MB
    h = hashlib.sha256(data).hexdigest()
    errors, done = [], []

    def up():
        try:
            done.append(pls.store_artifact(data, h))
        except Exception as e:   # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=up) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors and done == [h] * 8
    p = pls.artifact_path(h)
    assert hashlib.sha256(p.read_bytes()).hexdigest() == h
    assert not list(p.parent.glob("*.tmp"))   # no temp files left behind


def test_corrupt_stored_artifact_is_replaced(client):
    from openseti import pipelines as pls
    data = b"first-stage output " * 1000
    h = hashlib.sha256(data).hexdigest()
    p = pls.artifact_path(h)
    p.write_bytes(data[:100])   # a truncated file from an older race
    assert pls.store_artifact(data, h) == h
    assert p.read_bytes() == data
