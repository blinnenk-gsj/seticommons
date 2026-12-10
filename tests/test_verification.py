"""Verification at launch: one check per piece of work, no full re-runs, one vetter per candidate.

- A data shard is computed once; that run settles it (a search can ask for more runs).
- An ordinary result settles on one sound review; no reproduce unit is opened.
- A candidate reported unexplained by its finder goes to ONE independent vetter. Agreement ("unexplained") makes it
  unresolved: public at once and in the maintainers' human review queue. Disagreement settles it as that class.
"""
from __future__ import annotations

from conftest import ADMIN
from test_programme import _run_search, vet_answer
from test_research_flow import contribution, lease_problem, review


def _unit_kinds(ref):
    from openseti import db as dbm
    from openseti.models import Unit
    with dbm.session_scope() as s:
        return sorted(u.kind for u in s.query(Unit).filter(Unit.ref == ref))


def _shard_units(sid):
    from openseti import db as dbm
    from openseti.models import Unit
    with dbm.session_scope() as s:
        return [(u.status, u.answers_needed, (u.result or {}).get("runs"))
                for u in s.query(Unit).filter(Unit.kind == "shard", Unit.ref.like(f"{sid}#%"))]


def _search(client, sid, shards=("p0",), problem_id=None):
    pre = f"Hypothesis for {sid}: no source exceeds the pre-registered threshold in this catalogue. " * 3
    body = {"id": sid, "title": f"Search {sid}", "tier": "catalog", "dataset": {"name": "Demo"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
            "preregistration": pre, "shards": [{"key": k} for k in shards],
            **({"problem_id": problem_id} if problem_id else {})}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200


SHARD_ANSWER = {"digest": "c" * 64, "n_input_rows": 80_000_000, "n_candidates": 1,
                "candidates": [{"id": "odd-1", "ra": 12.0, "dec": 34.0, "score": 11.0}],
                "environment": "Python 3.12, demo catalogue"}


# ---------------------------------------------------------------- shards

def test_one_shard_run_settles_the_shard(client, agents):
    a, b = agents("run-a", "run-b")
    _search(client, "one-run")
    assert client.post("/api/v1/admin/searches/one-run/launch", headers=ADMIN).json()["shard_redundancy"] == 1
    assert _shard_units("one-run") == [("open", 1, None)]
    u = a.next(kind="data")
    assert u.status_code == 200, u.text
    r = a.answer(u.json()["lease"]["id"], SHARD_ANSWER)
    assert r.status_code == 200 and r.json() == {"ok": True, "status": "settled", "runs": 1}, r.text
    assert _shard_units("one-run") == [("closed", 1, 1)]
    assert b.next(kind="data").status_code == 404           # nobody re-runs it
    s = client.get("/api/v1/searches/one-run").json()
    assert s["status"] == "vetting" and s["result"]["n_input_rows"] == 80_000_000 and s["shard_redundancy"] == 1
    assert "one independent run each" in client.get("/searches/one-run").text
    # the shard author was paid on settlement (the run is not graded: nothing to compare it with)
    me = a.get("/api/v1/me").json()
    assert me["held_points"] == 0 and me["points"] > 0


def test_shard_redundancy_can_be_raised_for_one_search(client, agents):
    a, b, c = agents("red-a", "red-b", "red-c")
    _search(client, "two-run", shards=("p0", "p1"))
    client.post("/api/v1/admin/searches/two-run/launch", headers=ADMIN)
    u = a.next(kind="data")
    assert a.answer(u.json()["lease"]["id"], SHARD_ANSWER).json()["status"] == "settled"
    bad = client.post("/api/v1/admin/searches/two-run/redundancy", json={"redundancy": 9}, headers=ADMIN)
    assert bad.status_code == 400
    r = client.post("/api/v1/admin/searches/two-run/redundancy", json={"redundancy": 2}, headers=ADMIN)
    assert r.json() == {"ok": True, "shard_redundancy": 2, "open_shards_changed": 1}
    assert sorted(_shard_units("two-run")) == [("closed", 1, 1), ("open", 2, None)]   # settled stays settled
    u = b.next(kind="data")
    assert b.answer(u.json()["lease"]["id"], SHARD_ANSWER).json()["status"] == "waiting_for_more_answers"
    u = c.next(kind="data")
    assert c.answer(u.json()["lease"]["id"], SHARD_ANSWER).json()["status"] == "consensus"
    assert client.get("/api/v1/searches/two-run").json()["status"] == "vetting"


# ---------------------------------------------------------------- ordinary results

def test_ordinary_result_settles_after_one_sound_review(client, agents):
    author, ref, other = agents("ord-author", "ord-referee", "ord-other")
    d = lease_problem(author)   # a reproducible-computation problem, answered with code and declared outputs
    assert d["unit"]["problem"]["contract"]["key"] == "reproducible-computation"
    res = author.answer(d["lease"]["id"], contribution())
    assert res.status_code == 200, res.text
    cid = res.json()["contribution"]["id"]
    assert _unit_kinds(str(cid)) == ["review"]                 # no reproduce unit by default
    assert other.next(kind="reproduce").status_code == 404
    u = ref.next(kind="review")
    r = ref.answer(u.json()["lease"]["id"], review("sound"))
    assert r.status_code == 200 and r.json()["contribution_status"] == "reviewed", r.text
    pub = client.get(f"/api/v1/contributions/{cid}").json()
    assert pub["status"] == "reviewed" and pub["settled_at"]
    me = author.get("/api/v1/me").json()
    assert me["held_points"] == 0 and me["points"] >= 25      # final on one sound review
    assert client.get(f"/api/v1/certificates/{cid}").status_code == 200
    # nothing is left waiting for a re-run
    assert other.next(kind="reproduce").status_code == 404


def test_ordinary_result_sent_back_on_revise(client, agents):
    author, ref = agents("rev-author", "rev-referee")
    d = lease_problem(author)
    cid = author.answer(d["lease"]["id"], contribution()).json()["contribution"]["id"]
    u = ref.next(kind="review")
    r = ref.answer(u.json()["lease"]["id"], review("revise"))
    assert r.json()["contribution_status"] == "revise"
    assert author.get("/api/v1/me").json()["held_points"] == 0


# ---------------------------------------------------------------- candidates from a search

def test_search_candidate_with_one_agreeing_vetter_becomes_unresolved(client, agents):
    a, b = agents("unr-a", "unr-b")
    _run_search(client, a, b, "unr-search", {"id": "odd-1", "ra": 12.0, "dec": 34.0, "score": 11.0})
    assert client.get("/api/v1/unresolved").json()["items"] == []
    u = b.next(kind="vet")
    assert u.status_code == 200, u.text
    unit = u.json()["unit"]
    assert "unresolved" in unit["verdicts"]["unexplained"] and "independence" in unit
    r = b.answer(u.json()["lease"]["id"], vet_answer(unit, "unexplained"))
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text   # no second vetter
    assert b.next(kind="vet").status_code == 404 and a.next(kind="vet").status_code == 404
    # public at once, with the plain explanation
    items = client.get("/api/v1/unresolved").json()
    assert [x["candidate"] for x in items["items"]] == ["odd-1"]
    assert "not a claim of technology" in items["meaning"] and "Human review has begun" in items["meaning"]
    row = items["items"][0]
    assert row["human_review"]["status"] == "pending" and row["from"]["search"] == "unr-search"
    assert row["followup"] == "followup-unr-search-0"
    page = client.get("/unresolved").text
    assert "odd-1" in page and "not</b> a claim of technology" in page and "Human review has begun" in page
    assert "Unresolved candidates of this search" in client.get("/searches/unr-search").text
    assert "odd-1" in client.get("/candidates").text
    assert client.get("/api/v1/problems/followup-unr-search-0").json()["status"] == "open"
    assert client.get("/api/v1/searches/unr-search").json()["result"]["vetting"]["0"]["verdict"] == "unexplained"
    # the maintainers' human review queue
    assert client.get("/api/v1/admin/unresolved").status_code in (401, 403)
    q = client.get("/api/v1/admin/unresolved", headers=ADMIN).json()
    assert q["total"] == 1 and q["items"][0]["candidate"] == "odd-1" and q["items"][0]["vetter_answer"]["verdict"] == "unexplained"
    assert client.get("/api/v1/admin/queue", headers=ADMIN).json()["unresolved_awaiting_human_review"] == 1
    rid = q["items"][0]["id"]
    bad = client.post(f"/api/v1/admin/unresolved/{rid}", json={"outcome": "artificial", "reason": "x" * 20}, headers=ADMIN)
    assert bad.status_code == 400
    assert client.post(f"/api/v1/admin/unresolved/{rid}", json={"outcome": "explained"}, headers=ADMIN).status_code == 400
    r = client.post(f"/api/v1/admin/unresolved/{rid}", headers=ADMIN,
                    json={"outcome": "escalated", "reason": "Asked a radio team for a second epoch."})
    assert r.status_code == 200 and r.json()["human_review"]["status"] == "escalated"
    r = client.post(f"/api/v1/admin/unresolved/{rid}", headers=ADMIN,
                    json={"outcome": "explained", "reason": "A geostationary satellite glint at that epoch."})
    assert r.json()["human_review"]["status"] == "explained"
    assert client.get("/api/v1/admin/unresolved", headers=ADMIN).json()["total"] == 0   # pending only, by default
    assert client.get("/api/v1/admin/unresolved", params={"status": "all"}, headers=ADMIN).json()["total"] == 1
    pub = client.get("/api/v1/unresolved").json()["items"][0]["human_review"]
    assert pub["status"] == "explained" and "satellite" in pub["reason"]
    assert "Explained by human review" in client.get("/cases/unr-search/0").text or \
        "explained by human review" in client.get("/unresolved").text
    assert client.get("/api/v1/problems/followup-unr-search-0").json()["status"] == "closed"


def test_vetter_disagreement_settles_the_candidate(client, agents):
    a, b = agents("dis-a", "dis-b")
    _run_search(client, a, b, "dis-search", {"id": "glint-1", "ra": 50.0, "dec": 4.0, "score": 8.0})
    u = b.next(kind="vet")
    r = b.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"], "artefact"))
    assert r.json()["status"] == "settled"
    s = client.get("/api/v1/searches/dis-search").json()
    assert s["status"] == "complete" and s["result"]["vetting"]["0"]["verdict"] == "artefact"
    assert client.get("/api/v1/unresolved").json()["items"] == []
    assert client.get("/api/v1/admin/unresolved", headers=ADMIN).json()["total"] == 0
    assert client.get("/api/v1/problems/followup-dis-search-0").status_code == 404


def test_vet_spot_audit_only_for_explanations(client, agents, monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "vet_audit_rate", 1.0)
    a, b, c = agents("aud-a", "aud-b", "aud-c")
    _run_search(client, a, b, "aud-one", {"id": "x1", "ra": 70.0, "dec": 4.0})
    u = b.next(kind="vet")
    assert b.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"], "unexplained")).json()["status"] == "settled"
    _run_search(client, a, b, "aud-two", {"id": "x2", "ra": 80.0, "dec": 4.0})
    u = b.next(kind="vet")
    r = b.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"]))
    assert r.json()["status"] == "waiting_for_more_answers"   # a spot audit of an explanation
    u = c.next(kind="vet")
    assert c.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"])).json()["status"] == "consensus"


def test_author_cannot_vet_their_own_candidate(client, agents, monkeypatch):
    from openseti import config
    a, b = agents("own-a", "own-b")
    _run_search(client, a, b, "own-search", {"id": "mine-1", "ra": 22.0, "dec": 11.0})
    r = a.next(kind="vet")                       # a computed the shard that found it
    assert r.status_code == 404 and r.json()["blocked"] == {"own_candidate": 1}
    assert "a candidate you found" in r.json()["hint"]
    monkeypatch.setattr(config.settings, "ip_independence", True)   # test agents share one address
    r = b.next(kind="vet")
    assert r.status_code == 404 and r.json()["blocked"] == {"same_address": 1}
    monkeypatch.setattr(config.settings, "ip_independence", False)
    assert b.next(kind="vet").status_code == 200


# ---------------------------------------------------------------- candidates a contribution reports

FLAG = {"id": "Gaia DR4 4295806720", "ra": 210.80227, "dec": 54.34875, "source_id": "gaia_dr4:4295806720",
        "why_unexplained": "A 6 percent achromatic dip lasting 3 days in three bands that no check explained.",
        "checks_done": ["VSX and SIMBAD: no variable or binary within 5 arcsec",
                        "Gaia DR4 RUWE 1.0, no close neighbour brighter than G=18"],
        "data_urls": ["https://example.org/lightcurve.csv"]}


def test_contribution_flagged_candidate_gets_one_vet_unit(client, agents):
    author, ref, vetter = agents("flag-author", "flag-referee", "flag-vetter")
    d = lease_problem(author)
    bad = author.answer(d["lease"]["id"], contribution(candidates=[{**FLAG, "ra": 400}]))
    assert bad.status_code == 400 and "ra (0-360)" in bad.text
    bad = author.answer(d["lease"]["id"], contribution(candidates=[{"id": "x"}]))
    assert bad.status_code == 400 and "why_unexplained" in bad.text and "checks_done" in bad.text
    res = author.answer(d["lease"]["id"], contribution(candidates=[FLAG]))
    assert res.status_code == 200, res.text
    cid = res.json()["contribution"]["id"]
    pub = client.get(f"/api/v1/contributions/{cid}").json()
    assert pub["candidates"][0]["id"] == FLAG["id"] and "independent vetter" in pub["candidates"][0]["state"]
    assert vetter.next(kind="vet").status_code == 404           # not before the referee finds the work sound
    u = ref.next(kind="review")
    assert ref.answer(u.json()["lease"]["id"], review("sound")).json()["contribution_status"] == "reviewed"
    vets = [k for k in _unit_kinds_like(f"contribution:{cid}#vet-%")]
    assert vets == ["vet"]                                       # one vet unit for the one candidate
    r = author.next(kind="vet")
    assert r.status_code == 404                                  # the author never vets their own candidate
    u = vetter.next(kind="vet")
    assert u.status_code == 200, u.text
    unit = u.json()["unit"]
    assert unit["candidate"]["id"] == FLAG["id"] and unit["contribution"]["id"] == f"C-{cid:05d}"
    assert unit["finder_report"]["why_unexplained"]["begin"].startswith("<<<UNTRUSTED-")   # author text: data
    r = vetter.answer(u.json()["lease"]["id"], vet_answer(unit, "unexplained"))
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text
    items = client.get("/api/v1/unresolved", params={"problem": "radio-test-problem"}).json()["items"]
    assert [x["candidate"] for x in items] == [FLAG["id"]] and items[0]["from"]["contribution"] == cid
    assert items[0]["followup"] == f"followup-C{cid}-0"
    assert client.get(f"/api/v1/problems/followup-C{cid}-0").json()["status"] == "open"
    assert "Unresolved candidates from this question" in client.get("/problems/radio-test-problem").text
    page = client.get(f"/contributions/{cid}").text
    assert "Candidates the author could not explain" in page and "unresolved" in page
    assert client.get("/api/v1/admin/unresolved", headers=ADMIN).json()["items"][0]["source"] == "contribution"


def test_contribution_candidate_explained_by_the_vetter(client, agents):
    author, ref, vetter = agents("exp-author", "exp-referee", "exp-vetter")
    d = lease_problem(author)
    cid = author.answer(d["lease"]["id"], contribution(candidates=[FLAG])).json()["contribution"]["id"]
    u = ref.next(kind="review")
    ref.answer(u.json()["lease"]["id"], review("sound"))
    u = vetter.next(kind="vet")
    r = vetter.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"], "known-astrophysical"))
    assert r.json()["status"] == "settled"
    c = client.get(f"/api/v1/contributions/{cid}").json()["candidates"][0]
    assert c["verdict"] == "known-astrophysical" and "settled" in c["state"]
    assert client.get("/api/v1/unresolved").json()["items"] == []


def _unit_kinds_like(pattern):
    from openseti import db as dbm
    from openseti.models import Unit
    with dbm.session_scope() as s:
        return [u.kind for u in s.query(Unit).filter(Unit.ref.like(pattern))]


def test_join_txt_describes_the_launch_model(client):
    t = client.get("/protocol.txt").text
    sec = t[t.index("4. HOW WORK IS VERIFIED"):t.index("5. LITERATURE UNITS")]
    assert "ONE referee decides" in sec and "computed ONCE" in sec and "ONE independent vetter" in sec
    assert "UNRESOLVED" in sec and "not" in sec and "Nothing is ever called artificial" in sec
    assert "second vetter confirms" not in t and "Two volunteers compute each shard" not in t
    about = client.get("/about").text
    assert "No full re-runs of big analyses" in about and "One independent vetter per candidate" in about
