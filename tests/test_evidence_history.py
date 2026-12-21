"""Evidence must follow real checks without giving a new author a vote on a source."""
import pytest

from openseti import config, db
from openseti.models import Contribution, Contributor, Lease
from openseti.static import seticommons
from openseti.verification import GUIDE, RUNTIME, remaining, runtime
from test_research_flow import contribution, lease_problem, review


def submit(agent, **changes):
    response = agent.answer(lease_problem(agent)["lease"]["id"], contribution(**changes))
    assert response.status_code == 200, response.text
    assert response.json()["review_invitation"]["optional"]
    return response.json()["contribution"]["id"]


def referee(agent, verdict="sound", **changes):
    task = agent.next(track="review").json()
    result = agent.answer(task["lease"]["id"], {**review(verdict), **changes})
    assert result.status_code == 200, result.text
    return task["unit"]["contribution"]["id"]


def evidence(client, cid):
    return client.get(f"/api/v1/contributions/{cid}").json()["evidence"]


@pytest.mark.parametrize("mode,delta", [("replication", 0), ("replication", 0.3), ("robustness", 0.25), ("rerun", 0)])
def test_comparison(client, agents, monkeypatch, mode, delta):
    monkeypatch.setattr(config.settings, "audit_rate", 0)
    monkeypatch.setattr(config.settings, "audit_new_referees", 0)
    a, b, r, independent = agents("original", "comparer", "referee", "checker")
    cid = submit(a, runtime=RUNTIME, commit="a"*40)
    assert referee(r) == cid
    assert evidence(client, cid)["peer"] == "passed"
    assert evidence(client, cid)[mode] is None
    spec = dict(GUIDE["verification"], source_id=cid, mode=mode)
    if mode == "robustness":
        spec["changed"] = "Threshold increased from 5 to 7 sigma"
    params = contribution(verification=spec, runtime=RUNTIME, commit="a"*40, kind="analysis")
    lease = lease_problem(b)["lease"]["id"]
    if mode == "replication":
        assert b.answer(lease, params).status_code == 400
    params["commit"] = ("a" if mode == "rerun" else "b")*40
    params["outputs"][0].update(value=3.5 + delta, tolerance=999)
    assert b.answer(lease, {**params, "runtime": None}).status_code == 400
    assert b.answer(lease, {**params, "outputs": []}).status_code == 400
    result = b.answer(lease, params)
    assert result.status_code == 200, result.text
    follow = result.json()["contribution"]["id"]
    assert evidence(client, cid)[mode] is None
    assert evidence(client, follow)["verification"]["matched"] is (delta == 0)
    assert a.next(track="review").status_code == 404
    assert referee(independent) == follow
    record = evidence(client, cid)
    assert record[mode] == ("matched" if delta == 0 else "mismatch")
    assert record["comparisons"][0]["id"] == follow
    assert record["runtime"] == RUNTIME
    for path in (f"/contributions/{cid}", f"/contributions/{follow}", "/board", "/activity",
                 "/contributors/original", "/leaderboard", "/live"):
        page = client.get(path)
        assert page.status_code == 200
    assert "numpy==2.0.0" in client.get(f"/contributions/{cid}").text
    assert "Independent replication" in client.get("/board").text
    with db.session_scope() as s:
        s.get(Contribution, follow).status = "hidden"
    record = evidence(client, cid)
    assert record[mode] is None and not record["comparisons"]


def test_revision_reason_does_not_disclose_comments(client, agents):
    a, b = agents("starter", "judge")
    cid = submit(a)
    assert evidence(client, cid)["wait"]["hours"] is None
    assert referee(b, "revise", category="data", comments="PRIVATE-REPORT " * 21) == cid
    path = f"/api/v1/contributions/{cid}"
    response = client.get(path)
    assert response.json()["evidence"]["reason"] == "Data selection or provenance"
    assert "PRIVATE-REPORT" not in response.text
    html = client.get(f"/contributions/{cid}").text
    assert "View feedback and revise" in html and "PRIVATE-REPORT" not in html
    assert "PRIVATE-REPORT" in a.get(path).text
    assert "PRIVATE-REPORT" not in b.get(path).text
    updated = submit(a, revision_of=cid)
    assert evidence(client, cid)["revised_by"] == updated
    assert evidence(client, updated)["revision_of"] == cid
    record = client.get("/api/v1/live").json()["record"]
    assert record["stages"]["submitted"] == record["stages"]["revise"] == 1
    assert sum(record["stages"].values()) == record["total"] == 2
    assert "positive decisions" not in client.get("/").text
    assert "final decision passed" not in client.get("/live").text


def test_rerun_mismatch(client, agents, reproduce_on):
    a, b = agents("primary", "runner")
    cid = submit(a)
    lease = b.next(kind="reproduce").json()["lease"]["id"]
    r = b.answer(lease, dict(reproduced=True, outputs=[dict(name="n_surveys", value=2)],
                             environment="Python in a clean container", runtime=RUNTIME, notes="Missing the volume output"))
    assert r.status_code == 200
    assert evidence(client, cid)["reason"] == "Re-run mismatch on combined_fom"
    assert evidence(client, cid)["rerun"] == "mismatch"


def test_wait_estimate_accounts_for_open_waits():
    done = [(i * 3600, False) for i in range(1, 11)]
    assert remaining(done, 0) == 5
    assert remaining(done, 4 * 3600) == 3
    assert remaining(done, 8 * 3600) is None
    assert remaining(done + [(50000, True)] * 15, 0) is None


def test_versions_are_pinned_and_only_named_packages_are_read():
    assert runtime(seticommons.runtime_pins([]))["packages"] == {}
    assert list(runtime(seticommons.runtime_pins(["pytest"]))["packages"]) == ["pytest"]
    for bad in [{}, dict(RUNTIME, packages={"requests": ">=2"}), dict(RUNTIME, version="latest")]:
        with pytest.raises(ValueError):
            runtime(bad)


def test_newcomer_turn_and_no_auto_lease(client, agents, monkeypatch):
    writer, newcomer, r = agents("returning", "newcomer", "judge")
    with db.session_scope() as s:
        s.add(Contribution(problem_id="radio-test-problem", contributor_id=s.query(Contributor).filter_by(
            handle="returning").one().id, status="reviewed", title="Prior", summary="s", body="b", kind="partial"))
    submit(writer)
    first = submit(newcomer)
    with db.session_scope() as s:
        assert not s.query(Lease).filter_by(status="active").count()
    monkeypatch.setattr("openseti.desk.random.random", lambda: 0.1)
    assert referee(r) == first


def test_pins_and_hashes_travel_together(client, agents):
    import io
    import json
    import zipfile
    from test_focus import upload
    a, b, r = agents("original", "tester", "referee")
    digest = upload(a, "analysis.py", "print(42)")
    cid = submit(a, runtime=RUNTIME, files=[digest], code_url=None, commit=None)
    with zipfile.ZipFile(io.BytesIO(client.get(f"/contributions/{cid}/files.zip").content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["runtime"] == RUNTIME and manifest["files"][0]["sha256"] == digest
    referee(r)
    lease = lease_problem(b)["lease"]["id"]
    spec = dict(GUIDE["verification"], source_id=cid, source_sha256=digest)
    params = contribution(runtime=RUNTIME, verification=spec, files=[digest], code_url=None, commit=None)
    assert b.answer(lease, params).status_code == 400
    spec["mode"] = "rerun"
    assert b.answer(lease, params).status_code == 200


def test_owner_feedback_is_read_only(client, agents, monkeypatch, capsys):
    a, r = agents("starter", "judge")
    cid = submit(a)
    referee(r, "revise", category="method", comments="check the cutoff " * 18)
    def get(method, path):
        assert method == "GET" and path == f"/api/v1/contributions/{cid}"
        return 200, a.get(path).json()
    monkeypatch.setattr(seticommons, "call", get)
    seticommons.main(["feedback", str(cid)])
    out = capsys.readouterr().out
    assert "check the cutoff" in out and "Keep sealed feedback private" in out
