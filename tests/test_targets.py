"""Per-star tasks (targets.py): generation, lists, desk share, required outputs, first-by credit."""
from __future__ import annotations

import random
import shutil

import pytest

from conftest import FIXTURES, Agent, make_client

FAMILIES = """
targets:
  nearest: {file: targets/stars.csv, label: "three test stars"}
families:
- id: acc
  hunt: radio
  parent: radio-test-problem
  area: radio
  label: "Unexplained acceleration"
  question: "Is it being pushed?"
  score: 30
  record: {output: a_limit, best: min, unit: "m/s^2", says: "lowest limit"}
  title: "Is {name} being pushed? ({dist} pc)"
  done_when: "Done when the limit for {name} is reported."
  outputs:
    - {name: a_limit, says: "95% upper limit (m/s^2)"}
    - {name: verdict, says: "explained | unexplained"}
  statement: |
    One star: **{name}** (Gaia DR4 {sid}; {gliese}; {sptype}; {dist} pc).
- id: flash
  parent: radio-test-problem
  label: "Flashes"
  question: "Did it flash?"
  only: {g_max: 10}
  title: "Did {name} flash?"
  done_when: "Done when {name} is searched."
  outputs: [{name: n_candidates, says: "count"}, {name: hours, optional: true, says: "hours watched"}]
  statement: "One star: {name}."
"""
STARS = """source_id,common_name,simbad,gliese,hip,sptype,distance_pc,ra,dec,g_mag,k_mag,teff,mass,multiplicity,hg_pma_snr,accel_tan_snr
111,Star One,alf One,GJ 1,1,M5,1.3,10.0,-10.0,9.0,4.4,2900,0.12,1,1.8,3.5
222,Star Two,bet Two,,,K2,3.2,20.0,5.0,3.5,1.6,5000,0.8,1,,
333,,,,,T6,3.7,30.0,15.0,,,,,1,,
"""


@pytest.fixture()
def sclient(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed", seed)
    (seed / "targets").mkdir()
    (seed / "targets" / "stars.csv").write_bytes(STARS.encode())
    (seed / "target_families.yaml").write_bytes(FAMILIES.encode())
    (seed / "done_when_x.yaml").write_bytes(b'done_when:\n  radio-test-problem: {line: "Done when the volume is computed.", score: 42}\n')
    data = tmp_path / "data"
    data.mkdir()
    yield from make_client(data, monkeypatch, seed)


def test_generation_lists_and_pages(sclient):
    from openseti import targets as tg
    from openseti.db import session_scope
    from openseti.models import Problem
    with session_scope() as db:
        ids = sorted(p.id for p in db.query(Problem).filter(tg.TARGET))
        assert ids == ["t-acc-111", "t-acc-222", "t-acc-333", "t-flash-111", "t-flash-222"]   # 333 has no G
        p = db.get(Problem, "t-acc-111")
        assert p.parent_id == "radio-test-problem" and p.score == 30 and p.difficulty == "starter"
        assert p.done_when == "Done when the limit for Star One is reported." and "`a_limit`" in p.statement
        assert db.get(Problem, "t-acc-333").title.startswith("Is Gaia DR4 333")
        assert db.get(Problem, "radio-test-problem").done_when == "Done when the volume is computed."
    # question lists leave them out; the parent page shows per-star progress, not 5 children
    items = sclient.get("/api/v1/problems").json()["items"]
    assert not any(i["id"].startswith("t-") for i in items)
    assert sclient.get("/api/v1/problems", params={"tag": "star-task"}).json()["total"] == 5
    parent = sclient.get("/problems/radio-test-problem").text
    assert "Per-star tasks" in parent and "0 of 3 stars done" in parent and "Done when the volume is computed." in parent
    assert "42" in parent and "Awaiting a checked result" in parent
    page = sclient.get("/stars").text
    assert "Star One" in page and "Numbers to beat" in page and "n/a" in page
    assert sclient.get("/stars/111").status_code == 200 and sclient.get("/stars/999").status_code == 404
    assert "Is it being pushed?" in sclient.get("/stars/111").text
    home = sclient.get("/explore").text
    assert "3 nearby targets" in home and home.count('class="sky-star"') == 3
    assert "stars within 10 pc" not in home


def test_desk_share_outputs_and_first_credit(sclient):
    random.seed(3)
    kinds = set()
    for i in range(30):   # a fresh agent each time: a released unit cools down for its agent
        a = Agent(sclient, f"starry-{i}")
        r = a.next(kind="research")
        assert r.status_code == 200, r.text
        kinds.add(r.json()["unit"]["problem"]["id"].startswith("t-"))
        a.post("/api/v1/desk/release", lease=r.json()["lease"]["id"], reason="other")
    assert kinds == {True, False}   # both questions and per-star tasks are offered

    b = Agent(sclient, "solver")
    d = b.next(problem="t-acc-111").json()
    body = {"kind": "result", "title": "Star One acceleration limit",
            "summary": "The acceleration of Star One is fully explained; the limit is stated with code.",
            "body": "## Method\n\n" + "We combined the Gaia DR4 accelerations and subtracted companions. " * 6,
            "code_url": "https://github.com/example/acc", "commit": "abc1234",
            "outputs": [{"name": "a_limit", "value": 2e-9, "tolerance": 1e-10}]}
    r = b.answer(d["lease"]["id"], body)
    assert r.status_code == 400 and "verdict" in r.text
    body["outputs"].append({"name": "verdict", "value": "explained"})
    r = b.answer(d["lease"]["id"], body)
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]

    from openseti.contracts import evaluate
    from openseti.db import session_scope
    from openseti.models import Contribution, Problem
    with session_scope() as db:
        co = db.get(Contribution, cid)
        co.status = "reviewed"   # stand-in for review and re-run, covered in test_research_flow
        from openseti.contracts import after_positive
        after_positive(db, co)
        db.commit()
        assert db.get(Problem, "t-acc-111").status == "resolved"
        assert evaluate is not None
    page = sclient.get("/stars").text
    assert "done · solver" in page and "2e-09" in page and "First solves" in page
    assert "First checked by" in sclient.get("/stars/111").text


def test_optional_outputs_and_inherited_references(sclient):
    from openseti.db import session_scope
    from openseti.models import Problem
    from openseti.targets import required_outputs
    assert required_outputs("t-flash-222") == ["n_candidates"]
    with session_scope() as db:
        parent = db.get(Problem, "radio-test-problem")
        task = db.get(Problem, "t-flash-222")
        assert task.references == list(parent.references or [])
        assert "`hours` (optional)" in task.statement


def test_laser_ledger_lookup_and_brief_text(sclient):
    from openseti.targets import coverage_text
    assert sclient.get("/api/v1/ledgers/lasers").json()["total"] == 0
    assert sclient.get("/api/v1/ledgers/lasers/111").status_code == 404
    row = {"source_id": "111", "reines2002optical": "not searched", "reines2002_basis": "not in Nidever et al. 2002",
           "fields2025star": "searched", "fields2025_basis": "in Trifonov et al. 2020 HARPS list as GJ1",
           "tellis2017search": "not searched", "tellis2017_basis": "no KOA exposures"}
    t = coverage_text(row)
    assert "[[fields2025star]]: searched (in Trifonov" in t and "/api/v1/ledgers/lasers/111" in t
