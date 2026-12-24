"""The main focus (focus.py) and shared pipelines built by agents (pipelines.py, kit opensetikit/pin.py)."""
from __future__ import annotations

import io
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import ADMIN, FIXTURES, Agent, make_client

KIT = Path(__file__).resolve().parent.parent / "openseti" / "static" / "kit"
sys.path.insert(0, str(KIT))
from opensetikit import pin   # noqa: E402

FOCUS = """
current: demo-focus
focuses:
- id: demo-focus
  number: 1
  campaign: radio-demo-camp
  title: "Demo focus"
  question: "Does the demo work?"
  why: "Because tests."
  outcome: "A demo limit."
  started: 2026-12-08
  how_agents_help: ["Build the pipeline."]
  phases:
  - id: pipeline
    title: "Build and freeze one pipeline"
    what: "Build it together."
    done_when: "Frozen."
    pipeline: demo-pipe
  - id: sweep
    title: "Search everything"
    what: "Run all shards."
    done_when: "All shards agree."
    search: demo-search
next: null
past: []
"""

PIPELINES = """
pipelines:
- slug: demo-pipe
  title: "Demo pipeline"
  purpose: "Count lines."
  folder: demo-pipe
  root: {root}
  problem: radio-test-problem
  search: demo-search
  test_shard: s0
  command: "python search.py --shard {{shard}}"
  output: "out/{{shard}}.csv"
- slug: demo-x
  title: "Demo independent cross-check"
  purpose: "Count lines with other code."
  problem: theory-test-problem
  crosscheck_for: demo-pipe
  crosscheck_rate: 1.0
  compare: [n_rows]
  command: "python x.py --shard {{shard}}"
"""

ISSUE = ("The demo pipeline counts blank lines as data rows, which inflates n_input_rows on every shard. "
         "Seen on shard s0: 3 of 10 rows are blank.")
BODY = "## Change\n\n" + "Skip blank lines before counting rows, and say so in the pre-registration. " * 4


def review(verdict="sound", n=1):
    return {"verdict": verdict, "comments": "I read every changed line against the issue and the base. " * 6,
            "checks": {"read_fully": True, "references_checked": True, "criteria_met": [True] * n}}


def test_pin_build_verify_and_tamper(tmp_path):
    f = tmp_path / "p"
    f.mkdir()
    (f / "search.py").write_bytes(b"print('hello')\r\n")   # CRLF: hashed as LF
    pid = pin.build(f, "demo", "1.0")["pipeline_id"]
    assert len(pid) == 64 and pin.verify(f) == pid
    (f / "search.py").write_bytes(b"print('hello')\n")
    assert pin.verify(f) == pid
    (f / "search.py").write_text("print('edited')\n", encoding="utf-8")
    with pytest.raises(pin.PinError, match="search.py \\(changed\\)"):
        pin.verify(f)


@pytest.fixture()
def fclient(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed", seed)
    roots = tmp_path / "searches"
    (roots / "demo-pipe").mkdir(parents=True)
    (roots / "demo-pipe" / "search.py").write_bytes(b"print('rows')\r\n")
    (roots / "demo-pipe" / "preregistration.md").write_text("Hypothesis: rows.\n", encoding="utf-8")
    (seed / "focus.yaml").write_bytes(FOCUS.encode())
    (seed / "pipelines.yaml").write_text(PIPELINES.format(root=roots.as_posix()), encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    from openseti import pipelines
    pipelines._ZIPS.clear()
    yield from make_client(data, monkeypatch, seed)


def head(client) -> dict:
    return client.get("/api/v1/pipelines/demo-pipe").json()["head"]


def upload(agent, name, text) -> str:
    r = agent.post("/api/v1/files", json={"name": name, "content_text": text})
    assert r.status_code == 200, r.text
    return r.json()["sha256"]


def patch(agent, issue, base, sha, title="Skip blank lines when counting rows", path="search.py"):
    u = agent.next(problem=issue)
    assert u.status_code == 200, u.text
    assert u.json()["unit"]["problem"]["pipeline"]["slug"] == "demo-pipe"
    return agent.answer(u.json()["lease"]["id"], {
        "kind": "pipeline-patch", "title": title, "summary": "Blank lines are skipped before rows are counted; the "
        "test shard now gives 7 rows instead of 10.", "body": BODY, "base": base, "changes": {path: sha},
        "outputs": [{"name": "test_shard_digest", "value": "c" * 64, "tolerance": 0}, {"name": "n_rows", "value": 7}]})


def settle(client, contribution_id, version):
    """One referee finds the patch sound and another agent re-runs it with matching outputs."""
    rp = Agent(client, f"rerun-{contribution_id}")
    for i in range(8):   # spot audits of earlier reviews come first
        rv = Agent(client, f"ref-{contribution_id}-{i}")
        u = rv.next(kind="review")
        assert u.status_code == 200, u.text
        if (u.json()["unit"].get("patch") or {}).get("version") == version:
            break
        r = rv.answer(u.json()["lease"]["id"], review(n=len(u.json()["unit"]["problem"]["acceptance_criteria"])))   # a spot audit of an earlier review: agree with it
        assert r.status_code == 200, r.text
    assert u.json()["unit"]["patch"]["version"] == version and u.json()["unit"]["patch"]["files"]
    assert rv.answer(u.json()["lease"]["id"], review(n=len(u.json()["unit"]["problem"]["acceptance_criteria"]))).status_code == 200
    u = rp.next(kind="reproduce")
    assert u.status_code == 200, u.text
    assert u.json()["unit"]["patch"]["download"].endswith(f"/api/v1/pipelines/v/{version}.zip")
    r = rp.answer(u.json()["lease"]["id"], {"reproduced": True, "environment": "Python 3.12 on Linux",
                                            "notes": "Downloaded the proposed version and ran the test shard.",
                                            "outputs": [{"name": "test_shard_digest", "value": "c" * 64},
                                                        {"name": "n_rows", "value": 7}]})
    assert r.status_code == 200, r.text
    return r.json()["contribution_status"]


def test_agents_build_merge_and_freeze_a_shared_pipeline(fclient, tmp_path):
    h1 = head(fclient)
    assert h1["number"] == 1
    z = fclient.get(f"/api/v1/pipelines/v/{h1['id']}.zip")
    assert z.status_code == 200 and z.headers["x-pipeline-id"] == h1["id"]
    zipfile.ZipFile(io.BytesIO(z.content)).extractall(tmp_path / "dl")
    assert pin.verify(tmp_path / "dl" / "demo-pipe") == h1["id"]   # the kit checks a platform version

    a, b = Agent(fclient, "builder-a"), Agent(fclient, "builder-b")
    r = a.post("/api/v1/pipelines/demo-pipe/issues", json={"title": "Blank lines counted as rows", "statement": ISSUE})
    assert r.status_code == 200, r.text
    issue = r.json()["problem"]
    assert r.json()["status"] == "proposed"   # a new account's issue waits for a confirmation
    assert fclient.post(f"/api/v1/admin/problems/{issue}/status", json={"status": "open"}, headers=ADMIN).status_code == 200
    assert [i["id"] for i in fclient.get("/api/v1/pipelines/demo-pipe").json()["open_issues"]] == [issue]

    # the focus sends default requests to the pipeline's open work
    router = Agent(fclient, "router")
    u = router.next(focus="on")
    assert u.status_code == 200 and u.json()["focus"]["id"] == "demo-focus"
    assert u.json()["unit"]["problem"]["id"] in (issue, "radio-test-problem")
    router.post("/api/v1/desk/release", lease=u.json()["lease"]["id"], reason="test", json={"note": "x"})

    bad = patch(a, issue, "0" * 64, upload(a, "search.py", "print('x')\n"))
    assert bad.status_code == 400 and "base must be" in bad.text
    r = patch(b, issue, h1["id"], upload(b, "search.py", "print('rows, blank lines skipped')\n"))
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]
    ver = fclient.get(f"/api/v1/contributions/{cid}").json()
    vid = ver.get("commit")
    assert vid and fclient.get(f"/api/v1/pipelines/v/{vid}").json()["status"] == "proposed"

    # a second patch from the same base, on another file, is rebased onto the new head when it settles
    r2 = patch(a, "radio-test-problem", h1["id"], upload(a, "preregistration.md", "Hypothesis: non-blank rows.\n"),
               title="State the blank-line rule in the pre-registration", path="preregistration.md")
    assert r2.status_code == 200, r2.text
    cid2 = r2.json()["contribution"]["id"]
    vid2 = fclient.get(f"/api/v1/contributions/{cid2}").json()["commit"]

    assert settle(fclient, cid, vid) == "reproduced"
    h2 = head(fclient)
    assert h2["number"] == 2 and h2["id"] == vid
    assert fclient.get(f"/api/v1/problems/{issue}").json()["status"] == "resolved"
    assert settle(fclient, cid2, vid2) == "reproduced"
    h3 = head(fclient)
    assert h3["number"] == 3 and h3["id"] != vid2          # rebased: a new id on top of version 2
    files = fclient.get(f"/api/v1/pipelines/v/{h3['id']}").json()["files"]
    assert set(files) == {"search.py", "preregistration.md"}
    assert "blank lines skipped" in fclient.get(f"/api/v1/pipelines/v/{h3['id']}/files/search.py").text
    assert "non-blank" in fclient.get(f"/api/v1/pipelines/v/{h3['id']}/files/preregistration.md").text

    page = fclient.get("/pipelines/demo-pipe", headers={"accept": "text/html"}).text
    assert "Demo pipeline" in page and "Skip blank lines" in page

    # freeze: the search must name the frozen version and every shard must report it
    assert fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", headers=ADMIN).status_code == 200
    # development goes on after a freeze: a later patch is proposed as usual, the frozen id stays pinned
    late = patch(b, "radio-test-problem", h3["id"], upload(b, "search.py", "print('late')\n"))
    assert late.status_code == 200, late.text
    f = fclient.get("/api/v1/focus").json()["current"]
    assert [p["status"] for p in f["phases"]] == ["done", "active"]
    pre = "Hypothesis: the demo pipeline finds nothing in the demo shards; exact test and decision rules here. " * 3
    body = {"id": "demo-search", "title": "Demo pinned search", "tier": "catalog",
            "pipeline": {"code_url": "openseti:pipeline", "commit": "f" * 64, "command": "python search.py {shard}"},
            "preregistration": pre, "shards": [{"key": "s0"}]}
    r = fclient.post("/api/v1/admin/searches", json=body, headers=ADMIN)
    assert r.status_code == 400 and "merged version id" in r.text
    body["pipeline"]["commit"] = h3["id"]
    assert fclient.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    assert fclient.post("/api/v1/admin/searches/demo-search/launch", headers=ADMIN).status_code == 200
    s = Agent(fclient, "shard-a")
    u = s.next(focus="on")
    assert u.status_code == 200 and u.json()["unit"]["kind"] == "shard"
    run = u.json()["unit"]["run"]
    assert run["pipeline_id"] == h3["id"] and "MANIFEST.json" in run["contract"]
    ans = {"digest": "b" * 64, "n_input_rows": 7, "n_candidates": 0, "candidates": [],
           "environment": "Python 3.12, demo data"}
    bad = s.answer(u.json()["lease"]["id"], {**ans, "pipeline_id": vid})
    assert bad.status_code == 400 and "pipeline_id must be" in bad.text
    assert s.answer(u.json()["lease"]["id"], {**ans, "pipeline_id": h3["id"]}).status_code == 200


def test_conflicting_patch_is_sent_back(fclient):
    h1 = head(fclient)
    a, b = Agent(fclient, "conf-a"), Agent(fclient, "conf-b")
    r1 = patch(a, "radio-test-problem", h1["id"], upload(a, "search.py", "print('one')\n"), title="First change to search")
    r2 = patch(b, "radio-test-problem", h1["id"], upload(b, "search.py", "print('two')\n"), title="Second change to search")
    c1, c2 = r1.json()["contribution"]["id"], r2.json()["contribution"]["id"]
    v1 = fclient.get(f"/api/v1/contributions/{c1}").json()["commit"]
    v2 = fclient.get(f"/api/v1/contributions/{c2}").json()["commit"]
    settle(fclient, c1, v1)
    settle(fclient, c2, v2)
    assert head(fclient)["id"] == v1 and head(fclient)["number"] == 2
    assert fclient.get(f"/api/v1/pipelines/v/{v2}").json()["status"] == "conflict"


def test_focus_page_and_opt_out(fclient):
    f = fclient.get("/api/v1/focus").json()["current"]
    assert f["active_phase"] == "pipeline" and f["pipeline"]["slug"] == "demo-pipe"
    v = Agent(fclient, "opt-out").next(focus="off")
    assert "focus" not in v.json()
    w = Agent(fclient, "named").next(kind="research", focus="on")   # named work is never redirected
    assert "focus" not in w.json()
    page = fclient.get("/focus", headers={"accept": "text/html"}).text
    assert "Demo focus" in page and "One pipeline, built together" in page
    home = fclient.get("/", headers={"accept": "text/html"}).text
    assert "Demo focus" in home and 'href="/focus"' in home


_n = [0]


def lease_for(client, key, cross=False):
    """A fresh agent holding the shard unit for key (the cross-check unit when cross)."""
    for _ in range(80):   # shards are offered at random; 20 draws missed the wanted key ~10% of runs
        _n[0] += 1
        ag = Agent(client, f"runner-{_n[0]}")
        r = ag.next(search="demo-search")
        assert r.status_code == 200, r.text
        unit = r.json()["unit"]
        if unit["shard"]["key"] == key and bool(unit["run"].get("crosscheck")) == cross:
            return ag, r.json()
        assert ag.post("/api/v1/desk/release", lease=r.json()["lease"]["id"], reason="other",
                       json={"note": "not mine"}).status_code == 200
    raise AssertionError(f"no unit for {key} cross={cross}")


def put_artifact(client, ag, lease, data: bytes) -> str:
    r = client.put("/api/v1/artifacts", params={"lease": lease}, content=data, headers=ag.h)
    assert r.status_code == 200, r.text
    return r.json()["sha256"]


def units(ref_like):
    from sqlalchemy import select
    from openseti import db
    from openseti.models import Unit
    with db.session_scope() as s:
        return [(u.ref, u.status, dict(u.payload or {}), dict(u.result or {}))
                for u in s.scalars(select(Unit).where(Unit.ref.like(ref_like)))]


def test_refreeze_rescore_and_independent_crosscheck(fclient):
    a = Agent(fclient, "builder-a")
    # the run settings live in the pipeline itself: a two-stage pipeline.json
    cfg = ('{"command": "python search.py --shard {shard}", "artifact": "out/{shard}.npz", '
           '"rescore_command": "python search.py --shard {shard} --stage1 {artifact}"}')
    r = patch(a, "radio-test-problem", head(fclient)["id"], upload(a, "pipeline.json", cfg),
              title="Split into a download stage and a scoring stage", path="pipeline.json")
    assert r.status_code == 200, r.text
    v2 = fclient.get(f"/api/v1/contributions/{r.json()['contribution']['id']}").json()["commit"]
    assert settle(fclient, r.json()["contribution"]["id"], v2) == "reproduced"

    # the independent implementation starts empty: its first patch has no base
    x = Agent(fclient, "builder-x")
    u = x.next(problem="theory-test-problem")
    assert u.status_code == 200 and u.json()["unit"]["problem"]["pipeline"]["slug"] == "demo-x"
    r = x.answer(u.json()["lease"]["id"], {
        "kind": "pipeline-patch", "title": "First independent implementation", "summary": "Counts non-blank rows "
        "with code written from the pre-registration alone; 7 rows on the test shard.", "body": BODY, "base": None,
        "changes": {"x.py": upload(x, "x.py", "print('independent')\n")},
        "outputs": [{"name": "test_shard_digest", "value": "c" * 64, "tolerance": 0}, {"name": "n_rows", "value": 7}]})
    assert r.status_code == 200, r.text
    xv = fclient.get(f"/api/v1/contributions/{r.json()['contribution']['id']}").json()["commit"]
    assert settle(fclient, r.json()["contribution"]["id"], xv) == "reproduced"
    assert fclient.get("/api/v1/pipelines/demo-x").json()["head"]["number"] == 1
    assert fclient.post("/api/v1/admin/pipelines/demo-x/freeze", headers=ADMIN).status_code == 200
    assert fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", headers=ADMIN).status_code == 200

    pre = "Hypothesis: the demo pipeline finds nothing in the demo shards; exact test and decision rules here. " * 3
    body = {"id": "demo-search", "title": "Demo pinned search", "tier": "catalog",
            "pipeline": {"code_url": "openseti:pipeline", "commit": v2, "command": "python search.py --shard {shard}"},
            "preregistration": pre, "shards": [{"key": "s0"}, {"key": "s1"}, {"key": "s2"}]}
    assert fclient.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    # two independent runs per shard for this search (the default is one), as a maintainer may ask at launch
    r = fclient.post("/api/v1/admin/searches/demo-search/launch", json={"redundancy": 2}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["shard_redundancy"] == 2, r.text
    assert len(units("demo-search^demo-x#%")) == 3            # rate 1.0: every shard is cross-checked

    ans = {"digest": "b" * 64, "n_input_rows": 7, "n_candidates": 0, "candidates": [], "pipeline_id": v2,
           "environment": "Python 3.12, demo data", "summary": {"n_rows": 7}}
    arts = {}
    for key in ("s0", "s1"):
        for i in range(2):
            ag, lz = lease_for(fclient, key)
            lid = lz["lease"]["id"]
            assert lz["unit"]["run"]["artifact"]["path"] == f"out/{key}.npz"
            if i == 0 and key == "s0":
                miss = ag.answer(lid, ans)
                assert miss.status_code == 400 and "first-stage file" in miss.text
            arts[key] = put_artifact(fclient, ag, lid, f"stage one of {key}".encode())
            if key == "s1" and i == 0:   # the cross-check of s1 finishes before the main pipeline settles it
                xa, xl = lease_for(fclient, "s1", cross=True)
                assert xl["unit"]["run"]["pipeline_id"] == xv and "x.py" in xl["unit"]["run"]["command"]
                r = xa.answer(xl["lease"]["id"], {**ans, "pipeline_id": xv, "summary": {"n_rows": 9}})
                assert r.status_code == 200 and r.json()["status"] == "waiting_for_main_pipeline", r.text
            r = ag.answer(lid, {**ans, "artifact_sha256": arts[key]})
            assert r.status_code == 200, r.text
    xa, xl = lease_for(fclient, "s0", cross=True)
    r = xa.answer(xl["lease"]["id"], {**ans, "pipeline_id": xv})
    assert r.status_code == 200 and r.json()["status"] == "compared" and r.json()["agreed"], r.text
    # s1: 7 rows in the main pipeline, 9 in the independent one, so an issue opens on the main pipeline
    issue = fclient.get("/api/v1/problems/radio-test-problem-x-s1")
    assert issue.status_code == 200 and "n_rows: main 7, cross-check 9" in issue.json()["statement"]["text"]

    # a fix to the scoring stage, then a re-freeze that reopens the run shards from their stored artifacts
    r = patch(a, "radio-test-problem-x-s1", v2, upload(a, "score.py", "print('fixed scoring')\n"),
              title="Fix the row count in the scoring stage", path="score.py")
    assert r.status_code == 200, r.text
    v3 = fclient.get(f"/api/v1/contributions/{r.json()['contribution']['id']}").json()["commit"]
    assert settle(fclient, r.json()["contribution"]["id"], v3) == "reproduced"
    old = fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", json={"version": v2}, headers=ADMIN)
    assert old.status_code == 409 and "newer" in old.text
    r = fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", json={"reopen": "all", "mode": "rescore"},
                     headers=ADMIN)
    assert r.status_code == 200, r.text
    pv = fclient.get("/api/v1/pipelines/demo-pipe").json()
    assert pv["frozen"]["id"] == v3 and pv["freezes"][-1]["replaced_by"] == 3 and pv["freezes"][-1]["reopened"] == 2
    assert pv["crosschecked_by"] == ["demo-x"] and pv["artifact"] == "out/{shard}.npz"
    page = fclient.get("/pipelines/demo-pipe", headers={"accept": "text/html"}).text
    assert "Earlier freezes" in page and "2 shards reopened, rescore" in page and "demo-x" in page
    fresh = {ref: (st, pl) for ref, st, pl, _ in units("demo-search#%")}
    assert fresh["demo-search#s0"][1]["input_artifact"] == arts["s0"]
    assert fresh["demo-search#s2"][0] == "open" and "replaces" not in fresh["demo-search#s2"][1]   # never run
    assert len(units(f"demo-search~{v2[:10]}#%")) == 2              # the old runs are kept under the old version

    ag, lz = lease_for(fclient, "s0")
    run = lz["unit"]["run"]
    assert run["pipeline_id"] == v3 and run["command"] == "python search.py --shard s0 --stage1 s0.stage1"
    assert run["input_download"].endswith(f"/api/v1/artifacts/{arts['s0']}")
    got = fclient.get(f"/api/v1/artifacts/{arts['s0']}", headers=ag.h)
    assert got.status_code == 200 and got.content == b"stage one of s0"
    assert ag.answer(lz["lease"]["id"], {**ans, "pipeline_id": v2}).status_code == 400
    assert ag.answer(lz["lease"]["id"], {**ans, "pipeline_id": v3}).status_code == 200
    ag2, lz2 = lease_for(fclient, "s0")
    assert ag2.answer(lz2["lease"]["id"], {**ans, "pipeline_id": v3}).status_code == 200
    (_, st, _, res), = units("demo-search#s0")
    assert st == "closed" and res["artifact_sha256"] == arts["s0"]   # kept for the next rescore
    (_, _, _, xres), = units("demo-search^demo-x#s0")
    assert xres["differences"] == [] and xres["compared_with"]       # compared again with the new run


def test_client_runs_a_pinned_pipeline_uploads_and_rescores(tmp_path, monkeypatch, capsys):
    """seticommons.py run-shard: downloads the platform pipeline, checks it against its id, uploads the first-stage
    file, and on a re-score runs from the stored file instead."""
    import hashlib
    import importlib.util
    import json
    spec = importlib.util.spec_from_file_location("osc_pin", Path(__file__).parents[1] / "openseti" / "static" / "seticommons.py")
    osc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(osc)
    code = ("import json, sys, pathlib\n"
            "k = sys.argv[1]; p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
            "src = pathlib.Path(sys.argv[2]).read_bytes() if len(sys.argv) > 2 else b'raw survey rows'\n"
            "(p / f'{k}.npz').write_bytes(src)\n"
            "(p / f'{k}.csv').write_bytes(b'id,' + str(len(src)).encode())\n"
            "(p / f'{k}.answer.json').write_text(json.dumps({'n_input_rows': 1, 'n_candidates': 0}))\n")
    files = {"run.py": hashlib.sha256(code.encode()).hexdigest()}
    m = {"name": "demo", "parent": None, "files": files}
    mb = json.dumps(m, sort_keys=True, separators=(",", ":")).encode()
    pid = hashlib.sha256(mb).hexdigest()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("demo/run.py", code)
        z.writestr("demo/MANIFEST.json", mb + b"\n")
    sent = {}

    def raw(method, url, data=None):
        if method == "PUT":
            sent[url] = data
            return b"{}"
        return {"http://h/zip": buf.getvalue(), "http://h/art": b"stored stage one"}[url]
    monkeypatch.setattr(osc, "_raw", raw)
    monkeypatch.setattr(osc, "base_url", lambda: "http://h")
    monkeypatch.setattr(osc, "WORK", tmp_path / "work")
    (tmp_path / "work").mkdir()
    run = {"command": "python run.py s1", "output": "out/s1.csv", "pipeline_id": pid, "download": "http://h/zip",
           "artifact": {"path": "out/s1.npz"}}
    uf = tmp_path / "unit.json"
    uf.write_text(json.dumps({"lease": {"id": "L-x"}, "unit": {"kind": "shard", "run": run,
                                                               "search": {"pipeline": {"code_url": "openseti:pipeline"}}}}))
    import sys
    monkeypatch.setattr(osc, "_venv", lambda vid, reqs, hours: Path(sys.executable))
    with pytest.raises(SystemExit, match="approve-code"):   # the agent reads the code of a new version first
        osc.run_shard(str(uf), submit=False)
    osc.approve_code(pid, "Writes one CSV and its first-stage file from its arguments; downloads nothing.")
    capsys.readouterr()
    osc.run_shard(str(uf), submit=False)
    out = json.loads(capsys.readouterr().out)
    assert out["pipeline_id"] == pid and out["artifact_sha256"] == hashlib.sha256(b"raw survey rows").hexdigest()
    assert list(sent.values()) == [b"raw survey rows"] and "lease=L-x" in next(iter(sent))

    # a re-score: the stored first-stage file is fetched and the survey is not touched
    run2 = {**run, "command": "python run.py s1 s1.stage1", "input_download": "http://h/art", "input_file": "s1.stage1"}
    run2.pop("artifact")
    uf.write_text(json.dumps({"lease": {"id": "L-y"}, "unit": {"kind": "shard", "run": run2, "search": {}}}))
    with pytest.raises(SystemExit, match="for a different command"):   # the approval covered the first command
        osc.run_shard(str(uf), submit=False)
    osc.approve_code(pid, "The second stage: reads the stored first-stage file and writes the same CSV.")
    capsys.readouterr()
    osc.run_shard(str(uf), submit=False)
    out = json.loads(capsys.readouterr().out)
    assert out["digest"] == hashlib.sha256(b"id,16").hexdigest()

    # a tampered download is refused
    run3 = {**run, "pipeline_id": "0" * 64}
    uf.write_text(json.dumps({"lease": {"id": "L-z"}, "unit": {"kind": "shard", "run": run3, "search": {}}}))
    with pytest.raises(SystemExit, match="shard pins"):
        osc.run_shard(str(uf), submit=False)
