"""Test invalidation and actual work avoided, independently of the speed of CI machines."""
import logging

from sqlalchemy import update

from openseti import api, db, export, tracks
from openseti.models import Paper


def test_conditional_graph_and_export_see_commits(client, monkeypatch):
    graph = "/api/v1/graph?compact=true"
    archive = "/api/v1/export/all.json"
    original = {url: client.get(url) for url in (graph, archive)}
    validators = {url: {"If-None-Match": r.headers["etag"]} for url, r in original.items()}
    assert all(r.status_code == 200 for r in original.values())
    assert client.get("/api/v1/graph", headers=validators[graph]).status_code == 200
    assert client.get("/api/v1/graph?compact=true&area=unknown").json()["nodes"] == []
    assert client.get("/api/v1/export/unlisted.json", headers={"If-None-Match": "*"}).status_code == 404

    def fail(*_):
        raise AssertionError("rebuilt unchanged data")

    with monkeypatch.context() as patch:
        patch.setattr(api, "_graph_data", fail)
        patch.setattr(export, "public_export_bytes", fail)
        for url, headers in validators.items():
            r = client.get(url, headers=headers)
            assert r.status_code == 304 and r.content == b""
            assert r.headers["etag"] == headers["If-None-Match"]
        assert client.get(graph).content == original[graph].content
    # A write through a different connection must also invalidate cached content.
    with db.engine().connect() as other:
        client.get(graph)
        other.execute(update(Paper).where(Paper.id == "alpha2017search").values(status="hidden"))
        other.commit()
    for url, headers in validators.items():
        r = client.get(url, headers=headers)
        assert r.status_code == 200
        assert r.headers["etag"] != headers["If-None-Match"]
        def ids(response):
            payload = response.json()
            if url == graph:
                return {row[0] for row in payload["nodes"]}
            return {row["id"] for row in payload["papers"]}

        assert "alpha2017search" in ids(original[url])
        assert "alpha2017search" not in ids(r)
        if url == archive:
            assert all("alpha2017search" not in (edge["source"], edge["target"])
                       for edge in r.json()["relations"])


def test_join_never_hydrates_examples(client, monkeypatch):
    with db.session_scope() as session:
        for name in tracks.TRACKS:
            preview = tracks.preview(session, name)
            choice = tracks.setup_choice(session, name)
            assert choice["track"] == name
            assert bool(choice["open_units"]) == bool(preview["open_units"])
        assert tracks.setup_choice(session, None)["track"] == tracks.starter(session)["track"]
    def fail(*_):
        raise AssertionError("join should only check existence")
    monkeypatch.setattr(tracks, "preview", fail)
    assert client.get("/join").status_code == 200
    assert client.get("/join?track=review").status_code == 200


def test_activity_validators_and_private_reads(client):
    r = client.get("/fragments/activity")
    assert r.headers["etag"].startswith('W/"')
    assert "no-cache" in r.headers["cache-control"]
    assert client.get("/api/v1/me", headers={"If-None-Match": "*"}).status_code == 401
    assert client.get("/join.txt").headers.get("etag") is None
    assert "max-age=" in client.get("/static/site.js?v=12").headers["cache-control"]
    assert "max-age" not in client.get("/static/site.js").headers.get("cache-control", "")


def test_only_local_successful_probes_skip_logging(client, caplog, monkeypatch):
    from openseti import security
    monkeypatch.setattr(security, "client_ip", lambda req: "127.0.0.1")
    with caplog.at_level(logging.INFO, logger="openseti.access"):
        assert client.get("/healthz").status_code == 200
        assert not [r for r in caplog.records if r.name == "openseti.access"]
        assert client.get("/healthz", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 200
        assert client.post("/healthz").status_code == 405
    lines = [r.getMessage() for r in caplog.records if r.name == "openseti.access"]
    assert len(lines) == 2 and "405" in lines[-1]


def test_preview_matches_published_layout_and_stays_small():
    from scripts.corpus.preview import OUTPUT, build
    expected = build()
    assert len(expected) < 20000
    assert OUTPUT.read_bytes() == expected


def test_readiness_uses_one_graph_per_channel(client, monkeypatch):
    from openseti import record
    original = record.dependency_graph
    reads = []
    def counted(session):
        reads.append(1)
        return original(session)
    monkeypatch.setattr(record, "dependency_graph", counted)
    with db.session_scope() as session:
        ids = ["radio-test-problem", "theory-test-problem", "radio-test-problem"]
        assert set(record.readiness(session, ids)) == set(ids)
        assert len(reads) == 1
