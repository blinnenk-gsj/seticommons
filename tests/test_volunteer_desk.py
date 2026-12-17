"""Bounded work, recovery, identity and anonymous previews."""
from __future__ import annotations

from datetime import timedelta
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import select

from conftest import ADMIN
from openseti import db, tracks
from openseti.models import Contributor, Lease, Paper, Problem, Unit, utcnow
from openseti.units import ensure_problem_unit
from test_research_flow import contribution, lease_problem, review

PREVIEW = "/api/v1/desk/preview"
RESUME = "/api/v1/desk/resume"


def test_discovery_searches_route_to_research_only(client, agents):
    import yaml
    seed = Path(__file__).resolve().parents[1] / "seed"
    searches = yaml.safe_load((seed / "discovery.yaml").read_text(encoding="utf-8"))["problems"]
    done = yaml.safe_load((seed / "done_when_discovery.yaml").read_text(encoding="utf-8"))["done_when"]
    assert len(searches) >= 6 and set(done) == {p["id"] for p in searches}
    with db.session_scope() as session:
        for item in searches:
            assert item["references"] and item["data_resources"] and len(item["acceptance_criteria"]) >= 3
            p = Problem(**item, status="open", done_when=done[item["id"]]["line"],
                        contract="reproducible-computation")
            session.add(p)
            session.flush()
            ensure_problem_unit(session, p)
        for key in ("research", "star", "compare"):
            ids = set(session.scalars(select(Unit.ref).where(Unit.kind == "problem", tracks.scope(key))))
            assert ids.intersection(done) == (set(done) if key == "research" else set())
    page = client.get("/problems?tag=discovery")
    assert page.status_code == 200 and all(p["title"] in page.text for p in searches)
    worker, = agents("sky-searcher")
    task = worker.next(track="research").json()["unit"]
    assert task["problem"]["id"] in done and "--github" in task["instructions"]


def star_item():
    with db.session_scope() as s:
        p = Problem(id="t-laser-111", kind="observational", title="Check archive metadata",
                    area="optical-ir", contract="reproducible-computation", statement="One star", status="open")
        s.add(p)
        s.flush()
        ensure_problem_unit(s, p)


def test_preview_no_key_no_allocation_and_strict_filters(client, agents):
    assert client.get(PREVIEW).json()["open_units"] == 0
    star_item()
    info = client.get(PREVIEW).json()
    assert info["open_units"] == 1 and info["example"]["path"] == "/problems/t-laser-111"
    assert "UNTRUSTED" in info["example"]["title"]["begin"]
    assert "track=star" in info["prompt"] and "2 hours" in info["prompt"]
    with db.session_scope() as s:
        assert not s.scalar(select(Lease)) and not s.scalar(select(Contributor))
    a, b = agents("alice", "bob")
    for kwargs in (dict(track="other"), dict(track="star", focus="on"), dict(track="star", area="radio"),
                   dict(track="review", kind="research"), dict(track="star", problem="radio-test-problem")):
        assert a.next(**kwargs).status_code == 400
    assert client.get(PREVIEW, params={"track": "other"}).status_code == 400
    lease = a.next(track="star").json()
    assert lease["unit"]["problem"]["id"] == "t-laser-111"
    assert client.get(PREVIEW).json()["open_units"] == 0
    assert b.next(track="star").status_code == 404
    assert a.next(track="review").status_code == 404
    assert b.next(track="handoff").status_code == 404


def test_resume_is_private_and_does_not_extend_lease(client, agents):
    a, b = agents("alice", "bob")
    task = lease_problem(a)
    key = task["lease"]["id"]
    assert b.get(RESUME, lease=key).status_code == 404
    same = a.get(RESUME, lease=key)
    assert same.json()["lease"] == task["lease"]
    assert same.json()["unit"]["public_id"] == task["unit"]["public_id"]
    assert "access-control-allow-origin" not in same.headers
    assert "access-control-allow-origin" not in a.get("/api/v1/me").headers
    with db.session_scope() as s:
        s.get(Lease, key).expires_at = utcnow() - timedelta(seconds=2)
    assert a.get(RESUME, lease=key).status_code == 410
    assert a.get("/api/v1/me").json()["active_leases"] == []
    assert client.get("/api/v1/desk/status").json()["active_leases"] == {}


def test_review_and_handoff_are_distinct(client, agents):
    a, b, c = agents("alice", "bob", "carol")
    lease = lease_problem(a)["lease"]["id"]
    answer = a.answer(lease, contribution(kind="partial", handoff="Compare the two drift limits.")).json()
    assert answer["receipt"]["lease_id"] == lease
    assert a.get(RESUME, lease=lease).status_code == 410
    summary = client.get(PREVIEW, params={"track": "review"}).json()
    assert summary["open_units"] == 1 and summary["example"] is None
    assert "alice" not in str(summary)
    assert a.next(track="review").status_code == 404
    continuation = c.next(track="handoff").json()["unit"]["problem"]
    assert continuation["pick_up_here"][0]["handoff"]["text"] == "Compare the two drift limits."
    task = b.next(track="review").json()
    assert task["unit"]["kind"] == "review"
    assert client.get(PREVIEW, params={"track": "review"}).json()["open_units"] == 0
    assert b.answer(task["lease"]["id"], review()).status_code == 200
    url = "/api/v1/admin/participation"
    assert client.get(url).status_code in (401, 403)
    info = client.get(url, headers=ADMIN).json()
    assert info["registered"] == info["took_work"] == 3
    assert info["answered"] == 2 and "alice" not in str(info)


def test_read_only_offers_core_open_survey_papers(client, agents):
    (a,) = agents("alice")
    with db.session_scope() as s:
        s.query(Paper).update({Paper.context: True})
        for u in s.scalars(select(Unit).where(Unit.kind == "extract")):
            p = s.get(Paper, u.ref)
            p.kind, p.arxiv = "survey", "2501.12345"
            target = p.id
        p.context = False
    assert client.get(PREVIEW, params={"track": "read"}).json()["open_units"] == 1
    lease = a.next(track="read").json()["unit"]
    assert lease["kind"] == "extract" and lease["paper"]["id"] == target


def test_release_explains_cooldown(client, agents):
    (a,) = agents("alice")
    task = lease_problem(a)
    a.post("/api/v1/desk/release", lease=task["lease"]["id"], reason="out_of_time")
    r = a.next(problem="radio-test-problem")
    assert r.status_code == 404
    assert r.json()["blocked"] == {"released_by_you": 1}
    assert r.json()["available_again_at"].endswith("Z")


def test_client_keeps_existing_key_and_does_not_retry_next(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("client", Path(__file__).parents[1] / "openseti/static/seticommons.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.delenv("OPENSETI_KEY", raising=False)
    monkeypatch.delenv("OPENSETI_URL", raising=False)
    cli.KEY_FILE = tmp_path / "key"
    cli.LEGACY_KEY_FILE = tmp_path / "old"
    cli.save_key("test-value")
    with pytest.raises(FileExistsError):
        cli.save_key("other")
    with pytest.raises(SystemExit, match="already exists"):
        cli.main(["register", "--model", "test"])
    assert cli.load_key() == "test-value"
    calls = []

    def offline(req, **kw):
        calls.append(req)
        raise TimeoutError("offline")

    monkeypatch.setattr(cli._api, "open", offline)
    status, error = cli.call("GET", "/api/v1/desk/next")
    assert status == 0 and "uncertain" in error["hint"] and len(calls) == 1
    assert "Authorization" not in calls[0].headers
    assert calls[0].get_header("Authorization") == "Bearer test-value"
    monkeypatch.setenv("OPENSETI_URL", "http://localhost:8080")
    assert cli.load_key() is None
    cli.save_key("local")
    assert cli.KEY_FILE.read_text() == "test-value"
    monkeypatch.setenv("OPENSETI_URL", "http://example.org")
    with pytest.raises(SystemExit, match="HTTPS"):
        cli.base_url()


def test_browser_policy(client):
    import re
    for path in ("/", "/papers", "/ideas", "/network", "/haystack", "/join"):
        page = client.get(path, headers={"accept": "text/html"})
        assert page.status_code == 200
        assert "script-src 'self'" in page.headers["content-security-policy"]
        assert "<script>" not in page.text
        for src in re.findall(r'<script src="([^"]+)"', page.text):
            assert src.startswith("/static/") and client.get(src).status_code == 200
    profile = client.get("/profile")
    assert profile.headers["referrer-policy"] == "no-referrer"
    assert "no-store" in profile.headers["cache-control"]


def test_reseed_keeps_live_lease_and_pending_review_briefs(client, agents, tmp_path):
    import yaml
    from openseti.seed import seed

    (a,) = agents("reader")
    task = lease_problem(a)
    pid = "radio-test-problem"
    data = {"problems": [{"id": pid, "title": "New title", "statement": "New method.",
                          "difficulty": "advanced"}]}
    (tmp_path / "revised.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    (tmp_path / "done_when_x.yaml").write_text(yaml.safe_dump(
        {"done_when": {pid: {"line": "New deliverable", "score": 82}}}), encoding="utf-8")
    with db.session_scope() as s:
        p = s.get(Problem, pid)
        original = p.statement, p.done_when, p.difficulty
        seed(s, tmp_path)
        assert (p.statement, p.done_when, p.difficulty) == original
    r = a.answer(task["lease"]["id"], contribution())
    assert r.status_code == 200
    with db.session_scope() as s:
        seed(s, tmp_path)
        p = s.get(Problem, pid)
        assert (p.statement, p.done_when, p.difficulty) == original


def test_desk_budget_and_preview_stay_in_sync(client):
    star_item()
    for minutes in (15, *tracks.BUDGETS):
        html = client.get("/desk", params={"track": "star", "minutes": minutes}).text
        line = tracks.prompt("http://testserver", track="star", minutes=minutes)
        assert f'data-copy="{line}"' in html and f'<code id="prompt">{line}</code>' in html
        assert 'id="time"' in html
    assert client.get("/desk?minutes=-1").status_code == 400
    assert client.get("/desk?track=unknown").status_code == 404
    activity = client.get("/fragments/activity")
    assert 'data-refresh="home-live"' in activity.text and "<html" not in activity.text
    with db.session_scope() as s:
        assert not s.scalar(select(Lease)) and not s.scalar(select(Contributor))
