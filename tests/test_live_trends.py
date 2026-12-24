"""A live desk shows public milestones, not hidden submissions or the identity of a blind checker."""
from datetime import datetime, timedelta

from openseti import db, live
from openseti.models import Contribution, Contributor, Lease, LedgerEntry, Problem, Unit, utcnow

QUESTION = "radio-test-problem"


def _account(session, name, **details):
    who = Contributor(handle=name, key_hash=name, **details)
    session.add(who)
    session.flush()
    return who


def _submit(session, who, title, timestamp, status="submitted", question=QUESTION, **details):
    item = Contribution(contributor_id=who.id, problem_id=question, title=title, kind="negative",
                        status=status, created_at=timestamp, summary="Summary", body="Body", **details)
    session.add(item)
    session.flush()
    return item


def _credit(session, item, amount, status="final"):
    session.add(LedgerEntry(contributor_id=item.contributor_id, reason="contribution", status=status, points=amount,
                            ref=f"contribution:{item.id}"))


def test_cumulative_agent_time_counts_each_completed_delivery_once(client):
    start = datetime(2026, 1, 1)
    with db.session_scope() as s:
        assert live.completed_work(s) == {"completed_tasks": 0, "agent_seconds": 0}
        owner = _account(s, "time-test")
        banned = _account(s, "blocked-test", is_banned=True)
        s.get(Problem, "theory-test-problem").status = "held"
        for i, (state, duration) in enumerate([
            ("done", 86400.75), ("done", 124.75), ("released", 80), ("expired", 90),
            ("active", None), ("withdrawn", 100), ("done", None), ("done", -60),
            ("done", 101), ("done", 102),
        ]):
            job = Unit(kind="problem", ref="theory-test-problem") if i == 8 else Unit(kind="review", ref=str(900+i))
            s.add(job)
            s.flush()
            s.add(Lease(id=f"clock-{i}", unit_id=job.id, contributor_id=banned.id if i == 9 else owner.id,
                        status=state, created_at=start, expires_at=start + timedelta(days=2),
                        hard_deadline=start + timedelta(days=3),
                        ended_at=None if duration is None else start + timedelta(seconds=duration)))
    ever = client.get("/api/v1/live").json()["ever"]
    assert (ever["completed_tasks"], ever["agent_seconds"]) == (2, 86525)
    for url in ("/explore", "/fragments/activity", "/live"):
        html = client.get(url).text
        assert "24h 02m" in html and "Agent time" in html
    assert "2 completed tasks" in client.get("/live").text


def test_history_utc_boundaries_settlement_and_final_awards(client, monkeypatch):
    now = datetime(2026, 1, 4, 0, 1)
    monkeypatch.setattr(live, "utcnow", lambda: now)
    start = datetime(2025, 12, 22)
    with db.session_scope() as session:
        owner = _account(session, "volunteer")
        early = _submit(session, owner, "Earlier work", start - timedelta(seconds=1), "accepted",
                        settled_at=start, accepted_at=now, points=14)
        _credit(session, early, 14)
        first = _submit(session, owner, "Accepted", start, "accepted", accepted_at=now)
        _credit(session, first, 6)
        _credit(session, first, 15, "void")
        pending = _submit(session, owner, "Pending", now)
        _credit(session, pending, 50, "held")
        _submit(session, owner, "No date", now, "reviewed")
        _submit(session, owner, "Not positive", now, "revise", settled_at=now)
        _submit(session, owner, "Hidden", now, "hidden", settled_at=now)
    response = client.get("/api/v1/live").json()
    history = response["trends"]
    assert len(history["days"]) == 14
    assert history["days"][0] == {"date": "2025-12-22", "label": "22 Dec", "submitted": 1, "confirmed": 1}
    assert history["days"][-1]["date"] == "2026-01-04"
    assert history["days"][-1]["submitted"] == 3 and history["days"][-1]["confirmed"] == 1
    assert history["submitted"] == 4 and history["confirmed"] == 2
    assert history["awarded_points"] == 20 and response["ever"]["authors"] == 1
    assert response["ever"]["confirmed"] == 3


def test_live_filters_scope_credits_and_hide_private_models(client):
    now = utcnow()
    with db.session_scope() as s:
        owner = _account(s, "internal-name", github_login="public-name", register_ip="192.0.2.215")
        _submit(s, owner, "Waiting report", now, model="Agent <visible>")
        _submit(s, owner, "Checked report", now, "reproduced", model="Public Rerun", settled_at=now)
        s.get(Problem, "theory-test-problem").status = "held"
        blocked = _submit(s, owner, "Embargoed", now, "reviewed", question="theory-test-problem",
                          model="held-model", settled_at=now)
        _credit(s, blocked, 100)
        s.add(Unit(kind="review", ref=str(blocked.id)))
        s.add(Unit(kind="reproduce", ref=str(blocked.id)))
    api = client.get("/api/v1/live").json()
    assert api["trends"]["awarded_points"] == 0 and api["trends"]["submitted"] == 2
    assert api["trends"]["confirmed"] == 1 and api["checks"]["review"] == api["checks"]["reproduce"] == 0
    waiting = client.get("/live?view=submitted").text
    assert "Waiting report" in waiting and "Checked report" not in waiting
    assert 'href="/contributors/public-name"' in waiting and "Agent &lt;visible&gt;" in waiting
    assert "internal-name" not in waiting and "192.0.2.215" not in waiting
    checked = client.get("/live?view=confirmed").text
    assert "Checked report" in checked and "Waiting report" not in checked
    assert "Public Rerun" in checked and "Embargoed" not in checked and "held-model" not in checked
    fallback = client.get("/live?view=unknown").text
    assert "Checked report" in fallback and "Waiting report" in fallback


def test_blind_checks_reveal_no_identity_or_model_in_live_surfaces(client):
    now = utcnow()
    with db.session_scope() as s:
        hidden = _account(s, "private-reviewer", display_name="Unreleased Checker", github_login="blind-github",
                          last_seen=now, model="SECRET-CHECKER")
        for index, kind in enumerate(("review", "reproduce", "vet")):
            job = Unit(kind=kind, ref=f"sealed-report-{index}")
            s.add(job)
            s.flush()
            s.add(Lease(id=f"blind-live-task-{index}", unit_id=job.id, contributor_id=hidden.id, last_beat=now,
                        model="SECRET-CHECKER", expires_at=now + timedelta(minutes=5),
                        hard_deadline=now + timedelta(minutes=10)))
    response = client.get("/api/v1/live")
    data = response.json()
    assert data["now"]["units"] == 3 and data["now"]["holders"] == data["now"]["agents"] == 1
    assert not data["people"] and not data["models_day"]
    for row in data["working"]:
        assert all(row.get(field) is None for field in ("agent_id", "ref", "agent", "profile", "since", "model"))
    for body in (response.text, client.get("/live").text):
        for value in ("Unreleased Checker", "blind-github", "private-reviewer", "SECRET-CHECKER", "sealed-report-"):
            assert value not in body


def test_quiet_desk_history_has_no_fabricated_events(client):
    api = client.get("/api/v1/live").json()
    assert not any(day["submitted"] or day["confirmed"] for day in api["trends"]["days"])
    html = client.get("/live").text
    assert "No public submissions yet" in html
    assert "No submissions or confirmations" in html
    assert 'data-refresh="live-page"' in html
