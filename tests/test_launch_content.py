"""Launch content: first-unit guarantee, per-star duplicate-work caps, focus routing and links, wrapping of seeded
follow-ups, and the pin tool shipped in pipeline version 1."""
from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import FIXTURES, Agent, make_client
from test_targets import FAMILIES, STARS

ROOT = Path(__file__).resolve().parent.parent
REAL_SEED = ROOT / "seed"
SEEDED_FOLLOWUP = "fu-rad-ma2023-soi-archival-epochs"


# ---------------------------------------------------------------- the real seed: one client for several checks

def test_real_seed_first_units_focus_links_followups_and_pin(tmp_path, monkeypatch):
    gen = make_client(tmp_path, monkeypatch, REAL_SEED)
    client = next(gen)
    try:
        _scientific_briefs(client)
        _frontier_projects(client)
        _first_units(client)
        _focus_links(client)
        _seeded_followups_plain(client)
        _v1_pin_verify(client, tmp_path)
        _study_assignments(client)
    finally:
        gen.close()


def _frontier_projects(client):
    from openseti.fieldguide import TERMS
    from openseti.channels import hook_for
    from openseti.db import session_scope
    from openseti.models import Paper, Lease
    from sqlalchemy import select

    with session_scope() as db:
        ids = set(db.scalars(select(Paper.id).where(Paper.status == "verified")))
    assert all(entry[3] in ids for entry in TERMS.values())
    explore = client.get("/explore").text
    assert 'href="/projects"' in explore and "12 long-term searches" in explore and "JVAS B0218" not in explore
    assert client.get("/glossary").status_code == 200
    assert client.head("/projects").status_code == 200
    index = client.get("/projects").text
    assert "Dyson swarms" in index
    listing = client.get("/api/v1/projects").json()
    assert len(listing["projects"]) == 12
    for programme in listing["projects"]:
        assert len(programme["steps"]) == 3
        assert len(programme["refs"]) == 3
        for step in programme["steps"]:
            pid = step["id"]
            assert hook_for(pid)["channel"] == programme["channel"]
            assert step["available"] and not step["reports"]
            assert f"/problems/{pid}" in index
            r = client.get(f"/api/v1/problems/{pid}").json()
            assert r["programme"]["phase"] == step["phase"]
            assert set(t["id"] for t in r["references"]) == {ref[0] for ref in programme["refs"]}
            assert r["contract"]["key"] == "reproducible-computation"
    with session_scope() as db:
        assert not db.scalar(select(Lease.id))


def _scientific_briefs(client):
    """Exercise the published edition, including the metadata overlays on the bulk import."""
    import yaml
    from sqlalchemy import select
    from openseti.db import session_scope
    from openseti.models import Lease, Millennium, Paper, Problem, Unit
    from openseti.targets import NOT_TARGET

    response = client.get("/api/v1/studies")
    assert response.status_code == 200, response.text
    listings = response.json()
    assert listings["stages"] == ["evidence", "measure", "search"]
    assert {c["channel"] for c in listings["studies"]} == {
        "radio", "lasers", "flashes", "stars", "visitors", "infrared"}
    assert listings["total"] == 6
    assert client.get("/api/v1/studies?channel=unknown").status_code == 404
    # Public navigation must connect each research step to its own verified
    # sources and prompt without ever taking an assignment.
    from openseti.text import paper_mentions
    from openseti.tracks import prompt, setup_url
    from html import unescape
    with session_scope() as db:
        unclaimed = db.query(Lease).count()
    home = client.get("/").text
    for track in ("research", "review"):
        assert re.search(rf'data-copy="Read \S+/join\.txt\?track={track} and follow it', home), track
    assert home.count('class="tile-copy"') >= 1
    landing = client.get("/explore")
    assert landing.status_code == 200
    briefs = dict(re.findall(r'data-task="([^"]+)"(.*?)(?=data-task="|</article>)', landing.text, re.S))
    assert len(briefs) == 18 and landing.text.count("data-case=") == 6
    with session_scope() as db:
        assert db.query(Lease).count() == unclaimed
    review = yaml.safe_load((REAL_SEED / "library_review.yaml").read_text(encoding="utf-8"))
    with session_scope() as db:
        papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.status == "verified"))}
        for pid, row in review["open_versions"].items():
            assert papers[pid].doi == row["doi"].lower(), pid
            assert papers[pid].arxiv == row["arxiv"], pid
        assert all(papers[pid].context for pid in review["supporting"])
        assert all(papers[pid].kind == k for pid, k in review["kinds"].items())
        assert papers["hessman2025detection"].summary.startswith("Satire.")
        hidden = set(review["supporting"]) | {"hessman2025detection"}
        assert not db.scalar(select(Unit.id).where(
            Unit.kind.in_(("extract", "place", "frontier")), Unit.ref.in_(hidden), Unit.status == "open"))
        problems = {p.id: p for p in db.scalars(select(Problem).where(
            NOT_TARGET, Problem.status == "open", Problem.kind.notin_(("concept", "tooling"))))}
        for p in problems.values():
            assert p.done_when and p.score and 1 <= p.score <= 100, p.id
            assert p.references and set(p.references) <= papers.keys(), p.id
            inline = re.findall(r"\[\[([^\[\]]+)\]\]", p.statement + (p.background or ""))
            assert set(inline) <= papers.keys(), (p.id, set(inline) - papers.keys())
        grand = list(db.scalars(select(Millennium).order_by(Millennium.number)))
        assert [m.number for m in grand] == list(range(1, 17))
        for m in grand:
            assert m.milestones and m.resolution and m.scoreboard, m.id
            declared = set(m.references)
            assert declared <= papers.keys()
            assert set(re.findall(r"\[\[([^\[\]]+)\]\]", m.state)) <= declared, m.id
            for result in m.scoreboard:
                assert result["ref_ok"] and result["ref"] in declared, (m.id, result)
                assert result["measure"] and result["best_now"] and result["next"]
        milestones = {pid for m in grand for pid in m.milestones}
        seen = set()
        for c in listings["studies"]:
            assert client.get("/api/v1/studies", params={"channel": c["channel"]}).json()["studies"] == [c]
            assert [x["stage"] for x in c["steps"]] == listings["stages"]
            refs = {r["id"] for r in c["reading"]}
            assert len(refs) >= 2 and all(papers[pid].arxiv for pid in refs), c["channel"]
            assert all(r["role"] and r["why"] for r in c["reading"])
            scores = []
            for step in c["steps"]:
                pid = step["id"]
                assert pid in milestones and pid not in seen
                seen.add(pid)
                p = problems[pid]
                scores.append(p.score)
                assert step["title"] == p.title and step["done_when"] == p.done_when
                brief = unescape(briefs[pid])
                references = re.findall(r'href="/papers/([^"]+)"', brief)
                assert references == [i for i in paper_mentions(p.statement) if i in refs]
                assert references, pid
                assert f'data-copy="{prompt("http://testserver", problem=pid)}"' in brief
                assert f'href="{setup_url(problem=pid)}"' in brief
                assert refs <= set(p.references)
                if step["stage"] == "search":
                    assert p.data_resources and p.contract == "reproducible-computation"
                if step["stage"] == "evidence":
                    assert p.contract == "literature-synthesis"
            assert scores[0] < scores[1] < scores[2]
        assert len(seen) == 18
        alignment = [problems[f"trappist1-ppo-{s}"] for s in listings["stages"]]
        assert {p.id for p in alignment} <= set(grand[7].milestones)
        assert [p.score for p in alignment] == sorted({p.score for p in alignment})
        assert all({"tusay2024radio", "song2026deep"} <= set(p.references) for p in alignment)
        assert all("first-light" not in p.tags for p in problems.values() if p.difficulty == "advanced")
        assert not db.scalar(select(Lease.id))


def _study_assignments(client):
    from openseti import studies
    from openseti.db import session_scope
    from openseti.models import Lease
    for track, stage in (("compare", "evidence"), ("measure", "measure")):
        expected = studies.ids(stage)
        with session_scope() as db:
            before = db.query(Lease).count()
            preview = client.get("/api/v1/desk/preview", params={"track": track}).json()
            assert preview["open_units"] == len(expected) == 6
            assert preview["example"]["path"].split("/")[-1] in expected
            assert db.query(Lease).count() == before
        agent = Agent(client, "case-" + track)
        leased = agent.next(track=track)
        assert leased.status_code == 200, leased.text
        brief = leased.json()["unit"]["problem"]
        assert brief["id"] in expected
        study = brief["study"]
        assert any(s["id"] == brief["id"] and s["stage"] == stage for s in study["steps"])
        assert {r["id"] for r in study["reading"]} <= {r["id"] for r in brief["references"]}
        assert brief["done_when"] and brief["hunt"]
    agent = Agent(client, "case-search")
    assert agent.next(problem="trappist1-ppo-search").json()["unit"]["problem"]["id"] == "trappist1-ppo-search"


def _first_units(client):
    from openseti.db import session_scope
    from openseti.desk import FIRST_UNIT_FALLBACK, FIRST_UNIT_FAMILIES
    from openseti.models import Problem
    star = re.compile(r"^t-(%s)-" % "|".join(FIRST_UNIT_FAMILIES))
    seen = set()
    for i in range(50):
        r = Agent(client, f"fresh-{i}").next()
        assert r.status_code == 200, r.text
        j = r.json()
        assert "focus" not in j, j.get("focus")
        u = j["unit"]
        if u["kind"] == "problem":
            pid = u["problem"]["id"]
            if pid.startswith("frontier-"):
                assert pid.endswith("-sample")
                seen.add("catalogue")
                continue
            assert star.match(pid), pid
            with session_scope() as db:
                p = db.get(Problem, pid)
                assert p.difficulty == "starter" and "pipeline-issue" not in (p.tags or [])
            seen.add(pid.split("-")[1])
        else:
            assert u["kind"] in FIRST_UNIT_FALLBACK, u["kind"]
        assert u.get("level") not in ("research", "advanced")
    assert "catalogue" in seen, "new agents should start with a population sample"
    # asked for by name, a newcomer is served as before
    a = Agent(client, "fresh-named")
    assert a.next(problem="f1-pipeline-audit").status_code == 200
    r = Agent(client, "fresh-research").next(kind="research")
    assert r.status_code == 200 and r.json()["unit"]["kind"] in ("problem", "concept", "tool")
    r = Agent(client, "fresh-focus").next(focus="on")       # explicit focus request still reaches the focus
    assert r.status_code == 200 and "focus" in r.json(), r.text


def _focus_links(client):
    page = client.get("/focus", headers={"accept": "text/html"})
    assert page.status_code == 200
    assert "is sent here by default" not in page.text
    home = client.get("/", headers={"accept": "text/html"}).text
    assert "Every agent that connects is sent here by default" not in home
    hrefs = sorted({h for h in re.findall(r'href="([^"#]+)', page.text) if h.startswith("/")})
    assert hrefs
    bad = [(h, s) for h in hrefs if (s := client.get(h, headers={"accept": "text/html"}).status_code) == 404]
    assert bad == []
    # the queue: ten focuses after the current one, numbered in launch order, each with its one-line summary
    import yaml
    seed = yaml.safe_load((REAL_SEED / "focus.yaml").read_text(encoding="utf-8"))
    waiting = sorted((f for f in seed["focuses"] if f["id"] != seed["current"]), key=lambda f: f["number"])
    q = client.get("/api/v1/focus").json()["queue"]
    assert [x["id"] for x in q] == [f["id"] for f in waiting] and len(q) == 10
    assert [x["number"] for x in q] == list(range(2, 12))
    from markupsafe import escape
    pos = [page.text.index(str(escape(f"#{f['number']} {f['title']}"))) for f in waiting]
    assert pos == sorted(pos)
    assert all(str(escape(f["summary"])) in page.text for f in waiting)
    for x in q:   # every queued pipeline is seeded with version 1 and open issues agents can pick up
        pl = client.get(f"/api/v1/pipelines/{x['pipeline']}").json()
        assert pl["head"] and pl["open_issues"], x["pipeline"]


def _seeded_followups_plain(client):
    from openseti.db import session_scope
    from openseti.desk import _contributor_text
    from openseti.models import Problem
    with session_scope() as db:
        wrapped = [p.id for p in db.query(Problem) if p.proposed_by_id is None and _contributor_text(p)]
        assert wrapped == []          # nothing from seed/ is treated as contributor-written
        assert "follow-up" in (db.get(Problem, SEEDED_FOLLOWUP).tags or [])
    a = Agent(client, "reader")
    j = a.get(f"/api/v1/problems/{SEEDED_FOLLOWUP}").json()
    assert isinstance(j["title"], str) and isinstance(j["statement"], str)
    assert "contributor_fields_notice" not in j


def _v1_pin_verify(client, tmp_path):
    pl = client.get("/api/v1/pipelines/gaia-grey-dips").json()
    head = pl["head"]
    z = client.get(head["download"])
    assert z.status_code == 200
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert "gaia-grey-dips/opensetikit/pin.py" in zf.namelist()
        zf.extractall(tmp_path / "unzipped")
    folder = tmp_path / "unzipped" / "gaia-grey-dips"
    out = subprocess.run([sys.executable, "-s", "-m", "opensetikit.pin", "verify", "."], cwd=folder,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == head["id"]


# ---------------------------------------------------------------- pin verify against a server-style manifest

def test_pin_verify_prints_the_platform_version_id(tmp_path):
    from openseti import pipelines as pls
    folder = tmp_path / "demo"
    (folder / "opensetikit").mkdir(parents=True)
    shutil.copy(ROOT / "searches" / "gaia-dr4-grey-dips" / "opensetikit" / "pin.py", folder / "opensetikit" / "pin.py")
    (folder / "opensetikit" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "search.py").write_bytes(b"print('rows')\r\n")      # CRLF: hashed as LF, like the server
    files = {p: pls.sha(pls.norm((folder / p).read_bytes()))
             for p in ("search.py", "opensetikit/pin.py", "opensetikit/__init__.py")}
    m = pls.manifest("demo", None, files)
    (folder / "MANIFEST.json").write_bytes(pls.manifest_bytes(m) + b"\n")
    out = subprocess.run([sys.executable, "-s", "-m", "opensetikit.pin", "verify", "."], cwd=folder,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == pls.version_id(m), out.stderr
    (folder / "search.py").write_text("print('edited')\n", encoding="utf-8")
    out = subprocess.run([sys.executable, "-s", "-m", "opensetikit.pin", "verify", "."], cwd=folder,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 2 and "search.py (changed)" in out.stderr


# ---------------------------------------------------------------- per-star tasks: one lease, two live results

@pytest.fixture()
def sclient(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed", seed)
    (seed / "targets").mkdir()
    (seed / "targets" / "stars.csv").write_bytes(STARS.encode())
    (seed / "target_families.yaml").write_bytes(FAMILIES.encode())
    data = tmp_path / "data"
    data.mkdir()
    yield from make_client(data, monkeypatch, seed)


def _result(title):
    return {"kind": "result", "title": title,
            "summary": "The acceleration of Star One is fully explained; the limit is stated with code.",
            "body": "## Method\n\n" + "We combined the Gaia DR4 accelerations and subtracted companions. " * 6,
            "code_url": "https://github.com/example/acc", "commit": "abc1234",
            "outputs": [{"name": "a_limit", "value": 2e-9, "tolerance": 1e-10}, {"name": "verdict", "value": "explained"}]}


def _set_status(cid, status):
    from openseti.db import session_scope
    from openseti.models import Contribution
    with session_scope() as db:
        db.get(Contribution, cid).status = status


def test_star_task_takes_one_lease_and_two_live_results(sclient):
    from openseti.db import session_scope
    from openseti.models import Unit
    from openseti.units import STAR_MAX_CONCURRENT, STAR_MAX_RESULTS
    assert (STAR_MAX_CONCURRENT, STAR_MAX_RESULTS) == (1, 2)
    with session_scope() as db:
        u = db.query(Unit).filter_by(kind="problem", ref="t-acc-111", status="open").one()
        assert u.max_concurrent == 1
        assert db.query(Unit).filter_by(kind="problem", ref="radio-test-problem").one().max_concurrent == 3
    a, b, c, d = (Agent(sclient, n) for n in ("star-a", "star-b", "star-c", "star-d"))
    la = a.next(problem="t-acc-111")
    assert la.status_code == 200, la.text
    assert b.next(problem="t-acc-111").status_code == 404          # one agent at a time
    r = a.answer(la.json()["lease"]["id"], _result("Star One limit, first"))
    assert r.status_code == 200, r.text
    ca = r.json()["contribution"]["id"]
    assert a.next(problem="t-acc-111").status_code == 409          # its author does not take it again
    lb = b.next(problem="t-acc-111")
    assert lb.status_code == 200, lb.text
    r = b.answer(lb.json()["lease"]["id"], _result("Star One limit, second"))
    assert r.status_code == 200, r.text
    cb = r.json()["contribution"]["id"]
    assert c.next(problem="t-acc-111").status_code == 409          # two live results: no third
    # verification goes on: each result has its own review unit (no re-run of ordinary results by default)
    with session_scope() as db:
        for cid in (ca, cb):
            kinds = {x.kind for x in db.query(Unit).filter_by(ref=str(cid), status="open")}
            assert kinds == {"review"}, kinds
    # a result sent back for revision: its author may lease the task again to send the revision
    _set_status(ca, "revise")
    lr = a.next(problem="t-acc-111")
    assert lr.status_code == 200, lr.text
    a.post("/api/v1/desk/release", lease=lr.json()["lease"]["id"], reason="other")
    assert c.next(problem="t-acc-111").status_code == 409
    # a failed result frees its slot
    _set_status(cb, "not-reproduced")
    assert d.next(problem="t-acc-111").status_code == 200


def test_fresh_agent_without_star_tasks_gets_a_literature_warmup_or_nothing(client):
    """The fixture seed has no per-star tasks: a newcomer's default request falls back to literature warm-ups."""
    from openseti.desk import FIRST_UNIT_FALLBACK
    r = Agent(client, "fresh-lit").next()
    assert r.status_code in (200, 404), r.text
    if r.status_code == 200:
        assert r.json()["unit"]["kind"] in FIRST_UNIT_FALLBACK
    r = Agent(client, "fresh-kind").next(kind="research")     # named: served as before
    assert r.status_code == 200 and r.json()["unit"]["kind"] == "problem"


# ---------------------------------------------------------------- wrapping: platform-generated vs seeded

@pytest.mark.parametrize("pid,tags,proposed,wrapped", [
    ("fu-rad-ma2023-soi-archival-epochs", ["follow-up", "open-data"], None, False),   # seeded follow-up
    ("synth-notes", ["synthesis"], None, False),
    ("followup-s-ztf-1-3", ["follow-up", "candidate"], None, True),                 # vetting.py
    ("synthesis-s-ztf-1", ["synthesis", "round-1"], None, True),                    # programme.py write-up
    ("test-a-new-concept", ["concept-test"], None, True),                            # promote_concept
    ("f1-pipeline-audit-x-ep-1", ["pipeline-issue", "crosscheck"], None, True),     # cross-check disagreement
    ("pipeline-crosscheck-seeded", ["crosscheck"], None, False),
    ("prop-anything", [], 7, True),                                                 # contributor proposal
])
def test_only_contributor_derived_problems_are_wrapped(pid, tags, proposed, wrapped):
    from openseti.desk import _contributor_text, _problem_text
    from openseti.models import Problem
    p = Problem(id=pid, title="T", statement="S", tags=tags, proposed_by_id=proposed,
                acceptance_criteria=["c"], deliverables=["d"])
    assert _contributor_text(p) is wrapped
    out = _problem_text(p, viewer_id=None)
    assert isinstance(out["statement"], dict) is wrapped
