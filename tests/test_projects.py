"""Programme navigation and decision statistics use public, independently checked work."""
from openseti import db, projects
from openseti.models import Contribution, Contributor, Problem, Unit


def test_no_decision_is_not_zero_success(client):
    stats = client.get("/api/v1/projects").json()["community"]
    assert stats["decided"] == 0 and stats["positive_percent"] is None
    assert "No final review decisions yet." in client.get("/projects").text


def test_decisions_and_programmes_exclude_audits_revisions_and_holds(client, agents, monkeypatch):
    agents("sample-author")
    pid = "radio-test-problem"
    monkeypatch.setattr(projects, "programmes", lambda: [
        {"slug": "sample", "steps": [pid, "theory-test-problem"], "refs": []}])
    with db.session_scope() as s:
        who = s.query(Contributor).one()
        s.get(Problem, "theory-test-problem").status = "held"
        def add(status, problem=pid):
            c = Contribution(contributor_id=who.id, problem_id=problem, title="Trial", summary="s", body="b",
                             status=status, kind="result")
            s.add(c)
            s.flush()
            return c.id
        first = add("reviewed")
        audit = add("reviewed")
        add("reviewed", "theory-test-problem")
        for status in ("submitted", "revise", "rejected", "hidden", "contested", "withdrawn"):
            add(status)
        s.add(Unit(kind="review", ref=str(audit), status="open", payload={"audit": True}))
    response = client.get("/api/v1/projects").json()
    assert response["community"]["positive"] == 1
    assert response["community"]["decided"] == 2
    assert response["community"]["positive_percent"] == 50
    steps = response["projects"][0]["steps"]
    assert len(steps) == 1 and steps[0]["reports"] == [first]
    with db.session_scope() as s:
        s.query(Unit).filter_by(kind="review", ref=str(audit)).update({"status": "closed"})
    result = client.get("/api/v1/projects").json()
    assert result["community"]["positive_percent"] == 66.7
    assert result["projects"][0]["steps"][0]["reports"] == [first, audit]
