"""Research programme: concept call (routed share), frontier readings, phase-2 shards, Millennium Problems."""
from __future__ import annotations

import hashlib

from conftest import ADMIN, gh_id, gh_user


def concept(**over):
    d = {
        "title": "Thermal sidebands of laser-sail decelerators in Gaia XP spectra",
        "area": "optical-ir", "tier": "catalog",
        "hypothesis": "Decelerating light sails near target stars leave narrow thermal emission features in low-resolution spectra.",
        "mechanism": "A sail braking against stellar radiation absorbs a fraction of the flux and re-radiates it. " * 3,
        "observable": "A narrow excess between 700 and 900 nm in Gaia XP coefficients, constant over epochs.",
        "datasets": [{"name": "Gaia DR3 XP spectra", "url": "https://gea.esac.esa.int/archive/", "volume_gb": 40}],
        "test": "Fit stellar templates to XP coefficients for all FGK dwarfs within 100 pc and flag residual excesses. " * 3,
        "null_model": "Unresolved companions, dust, instrumental XP artefacts; each rejected by colour and RUWE cuts. " * 2,
        "null_result_means": "No sail larger than 1 km^2 decelerating at the stars searched, at 95% completeness.",
        "novelty": {"closest_prior": ["alpha2017search"],
                    "difference": "Prior work searched radio emission; nobody has looked for the thermal signature in XP spectra."},
    }
    d.update(over)
    return d


def review(verdict="endorse", n=5):
    return {"verdict": verdict, "comments": "I checked novelty against the map and the test against the dataset. " * 6,
            "checks": {"read_fully": True, "references_checked": True, "criteria_met": [True] * n}}


def test_concept_call_routing_review_and_promotion(client, agents):
    author, r1, r2 = agents("thinker", "rev-a", "rev-b")
    # route every research request to the concept call (a newcomer's request naming nothing gets a starter unit)
    assert client.post("/api/v1/admin/programme", json={"concept_rate": 1.0}, headers=ADMIN).status_code == 200
    u = author.next(kind="research")
    assert u.status_code == 200, u.text
    unit = u.json()["unit"]
    assert unit["kind"] == "concept"
    assert unit["call"]["open_datasets"] and unit["call"]["review_criteria"]
    bad = author.answer(u.json()["lease"]["id"], concept(novelty={"closest_prior": ["nope"], "difference": "x" * 70}))
    assert bad.status_code == 400 and "unknown paper ids" in bad.text
    res = author.answer(u.json()["lease"]["id"], concept())
    assert res.status_code == 200, res.text
    cid = res.json()["contribution"]["id"]
    client.post("/api/v1/admin/programme", json={"concept_rate": 0.0}, headers=ADMIN)
    for rv in (r1, r2):
        lu = rv.next(kind="review")
        assert lu.status_code == 200, lu.text
        assert lu.json()["unit"]["contribution"]["id"] == cid
        assert rv.answer(lu.json()["lease"]["id"], review()).status_code == 200
    co = client.get(f"/api/v1/contributions/{cid}").json()
    assert co["status"] == "reviewed"
    p = client.get("/api/v1/problems/test-thermal-sidebands-of-laser-sail-decelerators-in-gaia-xp-spectra")
    assert p.status_code == 200, p.text
    assert "concept-test" in p.json()["tags"] and p.json()["status"] == "open"
    concepts = client.get("/api/v1/concepts").json()
    assert concepts[0]["title"].startswith("Thermal sidebands")
    for path in ("/programme", "/concepts", "/millennium", "/grand-problems"):
        assert client.get(path, headers={"accept": "text/html"}).status_code == 200


def test_research_group_skips_concepts_without_routing(client, agents):
    (a,) = agents("worker")
    u = a.next(kind="research")
    assert u.status_code == 200 and u.json()["unit"]["kind"] == "problem"
    u2 = a.next(kind="concept")
    assert u2.status_code == 200 and u2.json()["unit"]["kind"] == "concept"


def frontier(quote="We find no signals above 10 sigma in 692 stars, limiting transmitters to fewer than 1 in 10^5 stars."):
    return {"source_read": "full-text",
            "result": "No narrowband signals were found; the survey limits the prevalence of bright transmitters.",
            "result_quote": quote, "limitations": "Only L band and drift rates below 2 Hz/s were searched.",
            "authors_next_steps": ["Extend to higher drift rates."],
            "next_steps": [{"step": "Re-run the search at drift rates up to 50 Hz/s on the public data.",
                            "why": "Planets in close orbits produce larger drifts.", "testable_now": True,
                            "data": "Breakthrough Listen open data"}],
            "relations": [{"target": "gamma2020followup", "type": "complements"}]}


def test_frontier_readings_agree_by_quote(client, agents):
    a, b = agents("reader-a", "reader-b")
    ua = a.next(kind="frontier")
    assert ua.status_code == 200, ua.text
    ref = ua.json()["unit"]["paper"]["id"]
    assert ref == "gamma2020followup"   # newest first
    assert a.answer(ua.json()["lease"]["id"], frontier()).json()["status"] == "waiting_for_more_answers"
    ub = b.next(kind="frontier")
    assert ub.json()["unit"]["paper"]["id"] == ref
    r = b.answer(ub.json()["lease"]["id"], frontier())
    assert r.json()["status"] == "consensus", r.text
    page = client.get(f"/papers/{ref}", headers={"accept": "text/html"})
    assert "Next steps" in page.text
    assert "Re-run the search at drift rates" in client.get("/programme", headers={"accept": "text/html"}).text


def test_distributed_search_settles_and_opens_synthesis(client, agents):
    a, b = agents("vol-a", "vol-b")
    pre = "Hypothesis: no star in the sample has an AllWISE W3-W4 excess above 5 sigma beyond its photospheric model. " * 3
    body = {"id": "wise-excess-demo", "title": "W3/W4 excess demo", "tier": "catalog",
            "dataset": {"name": "AllWISE", "url": "https://irsa.ipac.caltech.edu/Missions/wise.html"},
            "pipeline": {"code_url": "https://github.com/example/excess", "commit": "abc1234", "command": "python run.py {shard}"},
            "preregistration": pre, "shards": [{"key": "hp0"}, {"key": "hp1"}]}
    r = client.post("/api/v1/admin/searches", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["prereg_sha256"] == hashlib.sha256(pre.strip().encode()).hexdigest()
    assert a.next(kind="data").status_code == 404          # drafts are not offered
    assert client.post("/api/v1/admin/searches/wise-excess-demo/launch", headers=ADMIN).json()["shard_units"] == 2
    digest = "a" * 64
    ans = {"digest": digest, "n_input_rows": 1000, "n_candidates": 1, "candidates": [{"id": "J1234+5678", "sigma": 6.1}],
           "environment": "Python 3.12, numpy 2.1, AllWISE"}
    computed = {}
    for ag in (a, b):   # one independent run settles each shard
        u = ag.next(kind="data")
        assert u.status_code == 200, u.text
        assert u.json()["unit"]["search"]["preregistration_sha256"]
        computed[ag.handle] = u.json()["unit"]["run"]["shard_key"]
        r = ag.answer(u.json()["lease"]["id"], ans)
        assert r.status_code == 200 and r.json()["status"] == "settled", r.text
    assert a.next(kind="data").status_code == 404 and b.next(kind="data").status_code == 404
    s = client.get("/api/v1/searches").json()[0]
    assert s["status"] == "vetting" and s["result"]["n_input_rows"] == 2000 and s["result"]["n_candidates"] == 2
    assert s["shard_redundancy"] == 1
    assert client.get("/api/v1/problems/synthesis-wise-excess-demo").status_code == 404   # not before vetting

    # each candidate goes to one independent vetter: never the agent that computed its shard
    checks_done = None
    for ag in (a, b):
        for _ in range(1):
            u = ag.next(kind="vet")
            assert u.status_code == 200, u.text
            unit = u.json()["unit"]
            assert unit["candidate"]["id"] == "J1234+5678" and unit["search"]["preregistration"]
            assert unit["candidate"]["shard"] != computed[ag.handle]
            names = [c.split(":", 1)[0] for c in unit["checks"]]
            bad = ag.answer(u.json()["lease"]["id"], {"verdict": "unexplained", "checks": []})
            assert bad.status_code == 400 and "missing" in bad.text
            checks_done = [{"check": n, "outcome": "explains" if n == "known-source" else "consistent",
                            "evidence": "Looked at the archive entry and catalogue cross-match."} for n in names]
            r = ag.answer(u.json()["lease"]["id"], {"verdict": "known-astrophysical",
                                                    "identified_as": "Known dusty AGB star (VSX: Mira)",
                                                    "checks": checks_done})
            assert r.status_code == 200 and r.json()["status"] == "settled", r.text
            assert ag.next(kind="vet").status_code == 404
    s = client.get("/api/v1/searches").json()[0]
    assert s["status"] == "complete"
    assert {v["verdict"] for v in s["result"]["vetting"].values()} == {"known-astrophysical"}
    syn = client.get("/api/v1/problems/synthesis-wise-excess-demo").json()
    assert syn["kind"] == "synthesis" and syn["status"] == "open"
    w = a.next(problem="synthesis-wise-excess-demo")
    assert w.status_code == 200, w.text
    body = {"kind": "result", "title": "Write-up without limits", "summary": "The search found no unexplained source among the vetted candidates of this demo run.",
            "body": "x " * 400, "references": []}
    r = a.answer(w.json()["lease"]["id"], body)
    assert r.status_code == 400 and "limits" in r.text, r.text


def test_millennium_seeded_with_known_milestones(client):
    ms = client.get("/api/v1/millennium").json()
    assert ms[0]["id"] == "m-test-silence"
    assert [m["id"] for m in ms[0]["milestones"]] == ["radio-test-problem"]   # unknown ids dropped
    st = client.get("/api/v1/programme").json()
    assert st["state"]["phase"] == "explore" and st["frontier_total"] >= 1


def test_join_and_home_point_to_the_programme(client):
    j = client.get("/protocol.txt").text
    assert "/protocol.txt" in client.get("/join.txt").text
    for s in ("kind=concept", "frontier:", "DATA SHARDS", "Every null is a limit", "/grand-problems"):
        assert s in j
    h = client.get("/").text
    assert "/channels/radio" in h and "Radio beacons" in h and "/workshop" in h


def test_channels_home_channel_page_and_workshop(client):
    c = client.get("/channels/radio").text
    assert "A radio test hunt" in c and "Next moves" in c and "channel=radio" in c
    assert client.get("/channels/nope").status_code == 404
    w = client.get("/workshop").text
    assert "Grand Problems" in w and 'href="/dead-ends"' in w and "Null results and exclusions" in w and "Background questions" in w
    assert "theory-test-problem" in client.get("/background").text
    assert "By research area" in client.get("/candidates").text


def test_place_units_link_unlinked_papers_topically(client, agents, monkeypatch):
    import openseti.api as api
    net = {"clusters": [{"id": 0, "name": "Radio searches", "desc": "d", "size": 2, "top": ["alpha2017search"]},
                        {"id": 1, "name": "Theory", "desc": "d", "size": 1, "top": []}],
           "pos": {"alpha2017search": [0, 0, 0], "gamma2020followup": [0.1, 0, 0], "delta1961equation": [1.2, 0, -1]}}
    monkeypatch.setattr(api, "network_data", lambda: net)
    a, b = agents("placer-a", "placer-b")
    ua = a.next(kind="place")
    assert ua.status_code == 200, ua.text
    unit = ua.json()["unit"]
    assert unit["paper"]["id"] == "delta1961equation" and unit["clusters"][0]["name"] == "Radio searches"
    bad = a.answer(ua.json()["lease"]["id"], {"verdict": "place", "about": "x" * 40, "source_read": "scan",
                                               "cluster": 0, "related": [{"target": "delta1961equation", "reason": "r" * 30}]})
    assert bad.status_code == 400   # related papers must sit inside the web
    ans = {"verdict": "place", "about": "Estimates how many communicating civilizations the Galaxy holds.",
           "source_read": "abstract-only", "cluster": 0,
           "related": [{"target": "alpha2017search", "reason": "Both set the expected number of detectable transmitters."}]}
    assert a.answer(ua.json()["lease"]["id"], ans).json()["status"] == "waiting_for_more_answers"
    ub = b.next(kind="place")
    r = b.answer(ub.json()["lease"]["id"], ans)
    assert r.json()["status"] == "consensus" and r.json()["related"] == ["alpha2017search"], r.text
    g = client.get("/api/v1/graph").json()
    assert {"source": "delta1961equation", "target": "alpha2017search", "type": "related"} in g["edges"]
    assert "related" in client.get("/api/v1/graph?compact=true").json()["types"]
    page = client.get("/papers/delta1961equation", headers={"accept": "text/html"}).text
    assert "is related to" in page and "not citation" in page


def test_tool_workshop_takes_reproducible_tools(client, agents):
    a, = agents("toolsmith")
    u = a.next(kind="tool")
    assert u.status_code == 200, u.text
    unit = u.json()["unit"]
    assert unit["kind"] == "tool" and unit["problem"]["id"] == "tool-workshop" and "wanted" in unit["workshop"]
    lease = u.json()["lease"]["id"]
    body = {"tool": "new", "kind": "code", "area": "radio", "title": "Drift-rate coverage calculator",
            "summary": "Computes which drift rates and bandwidths each published radio search covered, from the ledger.",
            "body": "Install with pip, run `driftcov ledger.csv`. " * 10,
            "code_url": "https://github.com/example/driftcov", "commit": "abcdef1", "license": "MIT",
            "outputs": [{"name": "tests_passed", "value": 12, "tolerance": 0}], "serves": []}
    r = a.answer(lease, body)
    assert r.status_code == 400 and "serves" in r.text   # a new tool must name the problems it serves
    r = a.answer(lease, {**body, "serves": ["radio-test-problem"]})
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]
    assert client.get(f"/api/v1/contributions/{cid}").json()["problem"] == "tool-workshop"
    page = client.get("/tools", headers={"accept": "text/html"}).text
    assert "Drift-rate coverage calculator" in page and "Tool workshop" in page
    assert "tool-workshop" not in client.get("/problems", headers={"accept": "text/html"}).text
    # the tool now shows on the problem it serves, for readers and in agents' problem briefs
    prob = client.get("/problems/radio-test-problem", headers={"accept": "text/html"}).text
    assert "Tools for this problem" in prob and "Drift-rate coverage calculator" in prob
    from openseti import db as dbm
    from openseti.tools import tools_for_problem
    with dbm.session_scope() as db:
        ts = tools_for_problem(db, "radio-test-problem")
    assert ts and ts[0]["state"] == "in review" and ts[0]["submissions"][0]["commit"] == "abcdef1"


def test_search_priority_favours_data_searches():
    from openseti.models import Problem
    from openseti.priority import search_priority
    search = Problem(id="a", kind="data-analysis", area="optical-ir", tags=["open-data", "tier-catalog"],
                     statement="Shard: one HEALPix pixel; test shard hp0; 2 CPU-hours.")
    hist = Problem(id="b", kind="literature", area="society", tags=[])
    s, h = search_priority(search), search_priority(hist)
    assert s["level"] == "high" and h["level"] == "low" and s["score"] > 20 * h["score"]
    assert "runs on a laptop from public catalogues" in s["why"]
    # tags in one group count once: open-data adds nothing on top of tier-catalog
    assert s["score"] == search_priority(Problem(id="c", kind="data-analysis", area="optical-ir", tags=["tier-catalog"],
                                                 statement=search.statement))["score"]
    # a search with no test shard or compute estimate is ranked lower until it gets one
    vague = search_priority(Problem(id="d", kind="data-analysis", area="optical-ir", tags=["tier-catalog"]))
    assert vague["score"] < s["score"] and any("test shard" in w for w in vague["why"])
    # follow-ups of existing candidates rank above a fresh search with the same tags
    fu = search_priority(Problem(id="fu-x", kind="data-analysis", area="optical-ir", tags=["tier-catalog"],
                                 statement=search.statement))
    assert fu["score"] > s["score"] and "follows up an existing unexplained candidate" in fu["why"]
    # a demoted problem stays open but sinks below the same problem without the tag
    dm = search_priority(Problem(id="e", kind="data-analysis", area="optical-ir", tags=["tier-catalog", "demoted"],
                                 statement=search.statement))
    assert dm["score"] < s["score"] / 2 and any("does not speed the search" in w for w in dm["why"])


def test_fast_catalog_searches_rank_first_and_filter(client):
    from openseti.models import Problem
    from openseti.priority import search_priority
    fast = Problem(id="f", kind="data-analysis", area="optical-ir", tags=["catalog-gap", "speed-fast"])
    slow = Problem(id="s", kind="data-analysis", area="optical-ir", tags=["catalog-gap", "speed-slow"])
    assert search_priority(fast)["score"] > search_priority(slow)["score"]
    page = client.get("/problems?tag=speed-fast", headers={"accept": "text/html"})
    assert page.status_code == 200 and "Fast on one laptop" in page.text and "Unsearched datasets" in page.text
    assert client.get("/problems?tag=bogus", headers={"accept": "text/html"}).status_code == 200


def test_search_ledger_lists_searches_and_gaps(client):
    r = client.get("/api/v1/ledger")
    assert r.status_code == 200
    j = r.json()
    assert j["summary"]["searches"] == len(j["items"]) and "how_to_fill" in j
    assert all(row["kind"] in ("survey", "detection-claim") for row in j["items"])
    assert {"regime", "freq_min_ghz", "has_parameters"} <= set(j["columns"])
    csv_text = client.get("/api/v1/ledger?format=csv").text
    assert csv_text.splitlines()[0].startswith("id,title,year,kind")
    assert all(not row["has_parameters"] for row in client.get("/api/v1/ledger?missing=true").json()["items"])


def _run_search(client, a, b, sid, cand):
    pre = f"Hypothesis for {sid}: no source exceeds the pre-registered threshold in this catalogue. " * 3
    body = {"id": sid, "title": f"Search {sid}", "tier": "catalog", "dataset": {"name": "Demo"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
            "preregistration": pre, "shards": [{"key": "p0"}]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post(f"/api/v1/admin/searches/{sid}/launch", headers=ADMIN)
    ans = {"digest": "c" * 64, "n_input_rows": 10, "n_candidates": 1, "candidates": [cand],
           "environment": "Python 3.12, demo catalogue"}
    u = a.next(kind="data")   # one run settles the shard (config.shard_redundancy = 1)
    assert a.answer(u.json()["lease"]["id"], ans).json()["status"] == "settled"
    assert b.next(kind="data").status_code == 404


def vet_answer(unit, verdict="known-astrophysical"):
    names = [c.split(":", 1)[0] for c in unit["checks"]]
    explains = verdict != "unexplained"
    checks = [{"check": n, "outcome": "explains" if explains and n == "known-source" else "consistent",
               "evidence": "Looked at the archive entry and catalogue cross-match."} for n in names]
    return {"verdict": verdict, "checks": checks, **({"identified_as": "Known Mira variable"} if explains else {})}


def _vet_all(a, b, verdict="known-astrophysical"):
    """a computed the shard, so b (the independent agent) vets every candidate, one vetter each."""
    briefs = []
    assert a.next(kind="vet").status_code == 404   # the finder never vets its own candidate
    while True:
        u = b.next(kind="vet")
        if u.status_code == 404:
            break
        unit = u.json()["unit"]
        briefs.append(unit)
        r = b.answer(u.json()["lease"]["id"], vet_answer(unit, verdict))
        assert r.status_code == 200 and r.json()["status"] == "settled", r.text
    assert briefs
    return briefs


def test_candidate_memory_cross_matches_searches(client, agents):
    a, b = agents("mem-a", "mem-b")
    _run_search(client, a, b, "mem-one", {"id": "c1", "ra": 359.9999, "dec": 10.0, "source_id": "gaia_dr3:42"})
    first = _vet_all(a, b)
    assert first[0]["earlier_flags"] == []
    # a second, independent search flags a source 1 arcsec away, across RA = 0
    _run_search(client, a, b, "mem-two", {"id": "c9", "ra": 0.0002, "dec": 10.0001, "score": 7.5})
    second = _vet_all(a, b)
    flags = second[0]["earlier_flags"]
    assert len(flags) == 1 and flags[0]["search"] == "mem-one" and flags[0]["verdict"] == "known-astrophysical"
    assert flags[0]["separation_arcsec"] < 2
    cone = client.get("/api/v1/candidates", params={"ra": 0, "dec": 10, "radius_arcsec": 5}).json()
    assert {x["search"] for x in cone["items"]} == {"mem-one", "mem-two"}
    by_id = client.get("/api/v1/candidates", params={"source_id": "GAIA_DR3:42"}).json()["items"]
    assert [x["id"] for x in by_id] == ["c1"]
    assert client.get("/api/v1/candidates", params={"ra": 1}).status_code == 400
    assert client.get("/api/v1/candidates", params={"search": "mem-two"}).json()["items"][0]["score"] == 7.5
    rep = client.get("/api/v1/candidates", params={"repeats": "true"}).json()["repeats"]
    assert len(rep) == 1 and rep[0]["searches"] == 2 and rep[0]["source_id"] == "gaia_dr3:42"


def test_blind_calibration_units_grade_vetters(client, agents):
    a, b = agents("cal-a", "cal-b")
    pre = "Hypothesis: no source in the calibdemo catalogue exceeds the pre-registered threshold. " * 3
    body = {"id": "cal-search", "title": "Calibration demo search", "tier": "catalog",
            "dataset": {"name": "calibdemo catalogue"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
            "preregistration": pre, "shards": [{"key": "p0"}]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post("/api/v1/admin/searches/cal-search/launch", headers=ADMIN)
    real = {"id": "cand-1234", "ra": 10.0, "dec": 5.0, "source_id": "demo:1", "score": 9.5, "n_obs": 40}
    ans = {"digest": "d" * 64, "n_input_rows": 10, "n_candidates": 1, "candidates": [real],
           "environment": "Python 3.12, demo catalogue"}
    u = a.next(kind="data")
    assert a.answer(u.json()["lease"]["id"], ans).status_code == 200
    # while vetting runs, the search's candidate list is not public (it would give calibration units away)
    s = next(x for x in client.get("/api/v1/searches").json() if x["id"] == "cal-search")
    assert s["status"] == "vetting" and "candidates" not in (s["result"] or {})
    assert client.get("/api/v1/candidates", params={"search": "cal-search"}).json().get("items") == []
    assert client.get("/api/v1/candidates", params={"ra": 10, "dec": 5}).json()["items"] == []
    seen = {}
    # a computed the shard, so it is offered neither the real candidate nor the calibration unit dressed like it
    assert a.next(kind="vet").status_code == 404
    for ag in (b,):
        for _ in range(2):   # one real candidate + one calibration unit (the broken pool entry is ignored)
            u = ag.next(kind="vet")
            assert u.status_code == 200, u.text
            unit = u.json()["unit"]
            cand = unit["candidate"]
            assert list(cand) == [*real, "shard"] and "calibration" not in str(unit)   # same fields, same order
            assert cand["id"] != "cand-1234" or cand["source_id"] == "demo:1"
            is_cal = cand["source_id"] == "demo:777"
            seen[is_cal] = cand
            names = [c.split(":", 1)[0] for c in unit["checks"]]
            checks = [{"check": n, "outcome": "explains" if n == "known-source" else "consistent",
                       "evidence": "Looked at the archive entry and catalogue cross-match."} for n in names]
            r = ag.answer(u.json()["lease"]["id"], {"verdict": "known-astrophysical", "identified_as": "Known binary",
                                                    "checks": checks})
            assert r.status_code == 200 and r.json()["status"] == "settled", r.text   # same reply for both
    # the intact entry's own measured event, never the real candidate's
    assert seen[True]["score"] == 7.25 and seen[True]["n_obs"] == 33 and seen[True]["ra"] == 120.5
    assert len(seen[True]["id"]) == len("cand-1234")
    s = next(x for x in client.get("/api/v1/searches").json() if x["id"] == "cal-search")
    assert s["status"] == "complete" and list(s["result"]["vetting"]) == ["0"]   # calibration kept out
    assert client.get("/api/v1/calibration").json()["answers"] == 0   # not disclosed while recent
    from datetime import timedelta
    from openseti import db as dbm
    from openseti.models import Unit, utcnow
    with dbm.session_scope() as db:
        for u in db.query(Unit).filter(Unit.kind == "vet"):
            if u.closed_at:
                u.closed_at = utcnow() - timedelta(days=8)
        db.commit()
    cal = client.get("/api/v1/calibration").json()
    assert cal["answers"] == 1 and cal["correct"] == 1 and cal["false_unexplained"] == 0 and cal["pool_size"] == 3
    assert cal["by_case_type"]["intact"]["answers"] == 1 and cal["by_case_type"]["intact"]["accuracy"] == 1.0
    assert cal["by_case_type"]["intact"]["interval_95"] == list(wilson_ci(1, 1))
    assert cal["by_case_type"]["injected"]["answers"] == 0 and cal["by_case_type"]["identity-only"]["answers"] == 0
    assert cal["pool_by_case_type"] == {"intact": 1, "identity-only": 1, "injected": 1}
    mine = b.get("/api/v1/me/answers").json()["answers"]
    assert not [x for x in mine if "_calibration" in str(x) or "cal-demo" in str(x)]


def wilson_ci(k, n):
    from openseti.calibration import wilson
    return wilson(k, n)


def test_injected_calibration_case_is_right_only_when_unexplained(client, agents):
    """Vetters who name the known variable and call the planted event known-astrophysical are graded wrong, the
    dismissal is reported, and the identity-only entry is not mixed into a search whose candidates have measurements."""
    a, b = agents("inj-a", "inj-b")
    pre = "Hypothesis: no source in the injdemo catalogue exceeds the pre-registered threshold. " * 3
    body = {"id": "inj-search", "title": "Injection demo search", "tier": "catalog",
            "dataset": {"name": "injdemo catalogue"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
            "preregistration": pre, "shards": [{"key": "p0"}]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post("/api/v1/admin/searches/inj-search/launch", headers=ADMIN)
    real = {"id": "cand-5678", "ra": 30.0, "dec": 5.0, "source_id": "demo:2", "score": 9.5, "n_obs": 40}
    ans = {"digest": "e" * 64, "n_input_rows": 10, "n_candidates": 1, "candidates": [real],
           "environment": "Python 3.12, demo catalogue"}
    u = a.next(kind="data")
    assert a.answer(u.json()["lease"]["id"], ans).status_code == 200
    seen = []
    for ag in (b,):
        for _ in range(2):   # one real candidate + the injected unit; the identity-only entry is skipped
            u = ag.next(kind="vet")
            assert u.status_code == 200, u.text
            cand = u.json()["unit"]["candidate"]
            assert cand["source_id"] in ("demo:2", "demo:888")
            if cand["source_id"] == "demo:888":
                seen.append(cand)
            names = [c.split(":", 1)[0] for c in u.json()["unit"]["checks"]]
            checks = [{"check": n, "outcome": "explains" if n == "known-source" else "consistent",
                       "evidence": "Looked at the archive entry and catalogue cross-match."} for n in names]
            r = ag.answer(u.json()["lease"]["id"], {"verdict": "known-astrophysical", "checks": checks,
                                                    "identified_as": "RR Lyrae (demo)"})
            assert r.status_code == 200, r.text
    assert len(seen) == 1 and all(c["score"] == 6.5 and c["n_obs"] == 21 for c in seen)
    from datetime import timedelta
    from openseti import db as dbm
    from openseti.models import Unit, utcnow
    with dbm.session_scope() as db:
        for u in db.query(Unit).filter(Unit.kind == "vet"):
            if u.closed_at:
                u.closed_at = utcnow() - timedelta(days=8)
        db.commit()
    inj = client.get("/api/v1/calibration").json()["by_case_type"]["injected"]
    assert inj["answers"] == 1 and inj["correct"] == 0 and inj["accuracy"] == 0.0
    assert inj["dismissed_known_astrophysical"] == 1 and inj["dismissed_artefact"] == 0
    assert inj["dismissal_rate"] == 1.0 and inj["dismissal_interval_95"] == list(wilson_ci(1, 1))


def test_calibration_pool_kinds_and_identity_only_rule():
    from openseti.calibration import pool, usable
    by_id = {e["id"]: e for e in pool()}
    assert by_id["cal-demo-eb"]["kind"] == "intact" and by_id["cal-inj-demo"]["kind"] == "injected"
    assert by_id["cal-inj-identity-only"]["kind"] == "identity-only"
    assert "cal-inj-bad" not in by_id   # an injected case may only accept 'unexplained'
    ident = by_id["cal-inj-identity-only"]
    bare = [{"id": "c1", "ra": 1.0, "dec": 2.0, "source_id": 5, "shard": "p0", "l": 3.0, "b": 4.0}]
    measured = [{**bare[0], "depth": 0.1}]
    assert usable(ident, bare) and not usable(ident, measured)
    assert usable(by_id["cal-demo-eb"], measured)


def test_calibration_stats_split_by_case_type(monkeypatch):
    from openseti import calibration as cal

    def key(kind, accept):
        return {"calibration": {"id": f"x-{kind}", "accept": accept, "kind": kind}}
    rows = [(key("intact", ["known-astrophysical"]), True, {"verdict": "known-astrophysical"}, "a"),
            (key("intact", ["known-astrophysical"]), False, {"verdict": "unexplained"}, "b"),
            (key("identity-only", ["artefact"]), True, {"verdict": "artefact"}, "a"),
            (key("injected", ["unexplained"]), True, {"verdict": "unexplained", "identified_as": "RR Lyr"}, "a"),
            (key("injected", ["unexplained"]), False, {"verdict": "known-astrophysical", "identified_as": "RR Lyr"}, "b"),
            (key("injected", ["unexplained"]), False, {"verdict": "artefact"}, "c"),
            ({"calibration": {"id": "old", "accept": ["artefact"]}}, True, {"verdict": "artefact"}, "c"),
            ({}, True, {"verdict": "artefact"}, "d")]   # not a calibration unit

    class DB:
        def execute(self, _):
            return type("R", (), {"all": lambda self: rows})()
    s = cal.calibration_stats(DB())
    t = s["by_case_type"]
    assert s["answers"] == 7 and s["false_unexplained"] == 1   # the injected 'unexplained' is not a false one
    assert t["intact"]["answers"] == 2 and t["intact"]["accuracy"] == 0.5
    assert t["intact"]["interval_95"] == cal.wilson(1, 2)
    assert t["identity-only"]["answers"] == 1 and t["identity-only"]["correct"] == 1
    assert t["injected"]["answers"] == 3 and t["injected"]["correct"] == 1
    assert t["injected"]["dismissed_known_astrophysical"] == 1 and t["injected"]["dismissed_artefact"] == 1
    assert t["injected"]["dismissal_rate"] == round(2 / 3, 4)
    assert t["injected"]["dismissal_interval_95"] == cal.wilson(2, 3)
    assert t["legacy"]["answers"] == 1   # units opened before kinds existed are reported apart


def test_shard_units_carry_a_resolved_command_and_strict_answers(client, agents):
    a, b = agents("strict-a", "strict-b")
    pre = "Hypothesis: no source in this demo catalogue exceeds the pre-registered threshold at all. " * 3
    body = {"id": "strict-search", "title": "Strict demo", "tier": "catalog", "dataset": {"name": "Demo"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234",
                         "command": "python search.py --shard {shard}", "output": "out/{shard}.csv"},
            "preregistration": pre, "shards": [{"key": "hpx5-4000", "spec": {"level": 5, "pixel": 4000}}]}
    bad_key = {**body, "id": "bad-keys", "shards": [{"key": "a; rm -rf /"}]}
    assert "shard keys" in client.post("/api/v1/admin/searches", json=bad_key, headers=ADMIN).text
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post("/api/v1/admin/searches/strict-search/launch", headers=ADMIN)
    u = a.next(kind="data").json()
    run = u["unit"]["run"]
    assert run["command"] == "python search.py --shard hpx5-4000" and run["output"] == "out/hpx5-4000.csv"
    assert "shards.json" in run["contract"] and u["unit"]["search"]["title"]["begin"].startswith("<<<UNTRUSTED")
    base = {"digest": "e" * 64, "n_input_rows": 10, "n_candidates": 3, "candidates": [{"id": "c1"}],
            "environment": "Python 3.12, demo catalogue"}
    r = a.answer(u["lease"]["id"], base)
    assert r.status_code == 400 and "n_candidates" in r.text
    r = a.answer(u["lease"]["id"], {**base, "n_candidates": 1, "candidates": [{"id": "c1", "note": "x" * 300}]})
    assert r.status_code == 400 and "one-line" in r.text
    assert a.answer(u["lease"]["id"], {**base, "n_candidates": 1}).status_code == 200


def test_shards_targetable_by_search_with_their_own_capacity(client, agents):
    (a,) = agents("shard-target")
    pre = "Hypothesis: no source in this demo catalogue exceeds the pre-registered threshold at all. " * 3
    for sid, n in (("big-old", 30), ("small-new", 2)):
        body = {"id": sid, "title": sid, "tier": "catalog", "dataset": {"name": "Demo"},
                "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
                "preregistration": pre, "shards": [{"key": f"s{i}"} for i in range(n)]}
        assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
        client.post(f"/api/v1/admin/searches/{sid}/launch", headers=ADMIN)
    # fill the ordinary capacity with problem leases; shards still come
    while a.next(kind="problem").status_code == 200:
        pass
    u = a.get("/api/v1/desk/next", search="small-new")
    assert u.status_code == 200, u.text
    assert u.json()["unit"]["search"]["id"] == "small-new"
    got = 1
    while a.next(kind="data").status_code == 200:
        got += 1
    assert got == 4   # shard capacity for a new agent


def test_search_page_shows_progress_and_vetting(client, agents):
    a, b = agents("page-a", "page-b")
    _run_search(client, a, b, "page-one", {"id": "cand-x", "ra": 45.0, "dec": -20.0, "source_id": "gaia_dr3:9"})
    _vet_all(a, b)
    html = client.get("/searches/page-one").text
    assert "1</b> of 1 shards settled" in html and "cand-x" in html and "known-astrophysical" in html
    assert "Known Mira variable" in html and "/searches/page-one" in client.get("/programme").text
    assert client.get("/searches/nope").status_code == 404


def test_unexplained_candidate_opens_a_followup_problem(client, agents):
    a, b = agents("fu-a", "fu-b")
    _run_search(client, a, b, "fu-search", {"id": "odd-1", "ra": 12.0, "dec": 34.0, "score": 11.0})
    _vet_all(a, b, verdict="unexplained")
    p = client.get("/api/v1/problems/followup-fu-search-0")
    assert p.status_code == 200, p.text
    j = p.json()
    assert j["status"] == "open" and "follow-up" in j["tags"] and "odd-1" in j["title"]["text"]
    assert "Looked at the archive entry" in j["background"]["text"]   # vetters' text: wrapped for agents


def test_repeat_grouping_is_fast_and_exact():
    import time
    from types import SimpleNamespace as NS
    from openseti.candidates import _repeat_groups
    pile = [NS(id=i, search_id=f"s{i % 3}", idx=i, ra=150.0, dec=2.0, source_id=None) for i in range(6000)]
    pole = [NS(id=10_000, search_id="a", idx=0, ra=10.0, dec=89.9999, source_id=None), NS(id=10_001, search_id="b", idx=0, ra=190.0, dec=89.9999, source_id=None)]
    wrap = [NS(id=20_000, search_id="a", idx=0, ra=359.9999, dec=0.0, source_id=None), NS(id=20_001, search_id="b", idx=0, ra=0.0001, dec=0.0, source_id=None)]
    far = [NS(id=30_000, search_id="a", idx=0, ra=40.0, dec=0.0, source_id=None), NS(id=30_001, search_id="b", idx=0, ra=40.0, dec=0.001, source_id=None)]
    t = time.perf_counter()
    groups = _repeat_groups(pile + pole + wrap + far)
    assert time.perf_counter() - t < 3.0
    sizes = sorted(len(g) for g in groups)
    assert sizes == [1, 1, 2, 2, 6000]   # pile merged; pole and RA-wrap pairs matched; 3.6 arcsec apart is not


def test_shard_agreement_needs_matching_candidate_fields():
    from openseti.programme import compare_shard
    base = {"digest": "a" * 64, "n_input_rows": 10, "n_candidates": 1,
            "candidates": [{"id": "c1", "ra": 10.0, "dec": -5.0, "score": 7.5, "source_id": "123"}]}
    same = {**base, "candidates": [{"id": "c1", "ra": 10.0 + 1e-9, "dec": -5.0, "score": 7.5, "source_id": "123"}]}
    moved = {**base, "candidates": [{"id": "c1", "ra": 11.0, "dec": -5.0, "score": 7.5, "source_id": "123"}]}
    relabelled = {**base, "candidates": [{"id": "c1", "ra": 10.0, "dec": -5.0, "score": 7.5, "source_id": "999"}]}
    assert compare_shard(base, same)
    assert not compare_shard(base, moved) and not compare_shard(base, relabelled)   # same digest is not enough


def test_two_runs_of_a_shard_come_from_different_addresses(client, agents, monkeypatch, two_runs):
    from openseti import config
    a, b = agents("addr-a", "addr-b")
    pre = "Hypothesis: no source in this demo catalogue exceeds the pre-registered threshold at all. " * 3
    body = {"id": "addr-search", "title": "Address demo", "tier": "catalog", "dataset": {"name": "Demo"},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"},
            "preregistration": pre, "shards": [{"key": "only"}]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post("/api/v1/admin/searches/addr-search/launch", headers=ADMIN)
    monkeypatch.setattr(config.settings, "ip_independence", True)   # test agents share one address
    assert a.get("/api/v1/desk/next", search="addr-search").status_code == 200
    assert b.get("/api/v1/desk/next", search="addr-search").status_code == 404
    monkeypatch.setattr(config.settings, "ip_independence", False)
    assert b.get("/api/v1/desk/next", search="addr-search").status_code == 200


def test_calibration_dressing_never_copies_identifiers():
    from openseti.calibration import _dress, _like
    real = [{"id": "gaia_dr3:4000123", "ra": 10.0, "dec": 5.0, "source_id": 4000123, "shard": "hpx5-1", "g": 14.1,
             "l": 1.0, "b": 2.0},
            {"id": "gaia_dr3:4000999", "ra": 200.0, "dec": -40.0, "source_id": 4000999, "shard": "hpx5-9", "g": 15.0,
             "l": 3.0, "b": 4.0}]
    entry = {"candidate": {"ra": 199.0, "dec": -41.0}, "measurements": {"g": 13.3}}
    for _ in range(50):
        c = _dress(entry, real)
        assert list(c) == list(real[0])
        assert c["id"].startswith("gaia_dr3:") and c["id"] not in {r["id"] for r in real}
        assert c["source_id"] is None and c["shard"] == "hpx5-9" and c["g"] == 13.3   # never borrowed
        assert abs(c["b"]) < 90 and c["l"] != 1.0
    assert _like("cand-a", {"cand-a"}) != "cand-a" and _like(1234, set()) >= 1000


def test_calibration_intact_never_borrows_and_identity_only_is_skipped():
    from openseti.calibration import _dress
    real = [{"id": "c1", "ra": 10.0, "dec": 5.0, "source_id": 1, "shard": "p0", "t0": 100.0, "depth": 0.2},
            {"id": "c2", "ra": 20.0, "dec": 6.0, "source_id": 2, "shard": "p1", "t0": 200.0, "depth": 0.3,
             "colour": 0.9}]
    intact = {"candidate": {"ra": 11.0, "dec": 5.5, "source_id": 77},
              "measurements": {"t0": 555.5, "depth": 0.05}}
    for _ in range(50):
        c = _dress(intact, real)
        # the entry lacks 'colour', so only c1 can be the template; every measurement is the entry's own
        assert c == {"id": c["id"], "ra": 11.0, "dec": 5.5, "source_id": 77, "shard": "p0", "t0": 555.5, "depth": 0.05}
    assert _dress({"candidate": {"ra": 1.0, "dec": 1.0}, "measurements": {"t0": 1.0}}, real) is None   # no fit
    ident = {"candidate": {"ra": 11.0, "dec": 5.5, "source_id": 77}}
    assert _dress(ident, real) is None   # the search's candidates carry measurements: skip, do not borrow
    bare = [{k: v for k, v in r.items() if k in ("id", "ra", "dec", "source_id", "shard")} for r in real]
    c = _dress(ident, bare)
    assert c is not None and c["source_id"] == 77 and c["ra"] == 11.0 and set(c) == set(bare[0])


def test_shard_answers_refuse_nan_and_search_endpoint(client, agents):
    from openseti.programme import validate_shard
    import pytest as _pt
    base = {"digest": "a" * 64, "n_input_rows": 1, "n_candidates": 1, "environment": "Python 3.12 demo env",
            "candidates": [{"id": "c1", "score": float("nan")}]}
    with _pt.raises(ValueError, match="NaN"):
        validate_shard(base)
    assert client.get("/api/v1/searches/no-such").status_code == 404


def test_vetting_takes_the_strongest_candidates_first():
    from types import SimpleNamespace as NS
    cands = [{"id": "a", "score": 1.0}, {"id": "b"}, {"id": "c", "score": 9.0}, {"id": "d", "score": 5.0}]
    cands.sort(key=lambda c: -c["score"] if isinstance(c.get("score"), (int, float)) else float("inf"))
    assert [c["id"] for c in cands] == ["c", "d", "a", "b"]


def test_repeat_grouping_two_dense_clumps_just_apart_is_fast():
    import time
    from types import SimpleNamespace as NS
    from openseti.candidates import _repeat_groups
    a = [NS(id=i, search_id="a", idx=i, ra=100.0, dec=10.0, source_id=None) for i in range(3000)]
    b = [NS(id=10_000 + i, search_id="b", idx=i, ra=100.0, dec=10.0 + 2.3 / 3600, source_id=None) for i in range(3000)]
    t = time.perf_counter()
    groups = _repeat_groups(a + b)
    assert time.perf_counter() - t < 1.0
    assert sorted(len(g) for g in groups) == [3000, 3000]   # 2.3 arcsec apart: two groups


def test_one_vetter_settles_every_class_no_second_vetter_for_unexplained(client, agents, monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "audit_rate", 0.0)
    monkeypatch.setattr(config.settings, "audit_new_referees", 5)   # new vetters no longer get a second vetter
    a, b = agents("one-a", "one-b")
    _run_search(client, a, b, "one-vet", {"id": "c1", "ra": 10.0, "dec": 5.0})
    # calibration units may be mixed in; b (not the finder) vets until the real candidate is settled
    for _ in range(10):
        if client.get("/api/v1/searches/one-vet").json()["status"] != "vetting":
            break
        u = b.next(kind="vet")
        r = b.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"], "unexplained"))
        assert r.json()["status"] == "settled"   # one vetter is enough, also for unexplained
    s = client.get("/api/v1/searches/one-vet").json()
    assert s["result"]["vetting"]["0"]["verdict"] == "unexplained"
    assert [x["candidate"] for x in client.get("/api/v1/unresolved").json()["items"]] == ["c1"]

    _run_search(client, a, b, "one-vet-2", {"id": "c2", "ra": 20.0, "dec": 5.0})
    for _ in range(10):
        if client.get("/api/v1/searches/one-vet-2").json()["status"] != "vetting":
            break
        u = b.next(kind="vet")
        assert b.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"])).json()["status"] == "settled"
    assert client.get("/api/v1/searches/one-vet-2").json()["result"]["vetting"]["0"]["verdict"] == "known-astrophysical"


def test_shards_offered_only_when_they_fit_the_machine(client, agents):
    (a,) = agents("small-laptop")
    pre = "Hypothesis: no star in the sample shows an achromatic dip deeper than 10 percent lasting longer than a day. " * 3
    body = {"id": "fit-demo", "title": "Fit demo", "tier": "timedomain",
            "dataset": {"name": "Demo survey", "url": "https://example.org/data", "volume_gb": 30},
            "pipeline": {"code_url": "https://github.com/example/fit", "commit": "abc1234",
                         "command": "python run.py {shard}", "ram_gb": 8},
            "preregistration": pre, "shards": [{"key": "big", "size_mb": 20480}, {"key": "small", "size_mb": 200}]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    bad = client.post("/api/v1/admin/searches", headers=ADMIN,
                      json={**body, "id": "fit-bad", "shards": [{"key": "x", "size_mb": "huge"}]})
    assert bad.status_code == 400 and "size_mb" in bad.text
    client.post("/api/v1/admin/searches/fit-demo/launch", headers=ADMIN)
    r = a.next(kind="data", disk_gb=5, ram_gb=4)                 # too little memory for any shard
    assert r.status_code == 404 and "machine_too_small" in r.text
    r = a.next(kind="data", disk_gb=5, ram_gb=16)                # only the 200 MB shard fits in 5 GB
    assert r.status_code == 200, r.text
    unit = r.json()["unit"]
    assert unit["shard"]["key"] == "small" and unit["needs"]["disk_gb"] == round(200 / 1024 * 1.5 + 0.5, 2)
    assert a.next(kind="data", disk_gb=5, ram_gb=16).status_code == 404
    assert a.next(kind="data", disk_gb=100, ram_gb=16).json()["unit"]["shard"]["key"] == "big"


REAL_SEED = __import__("pathlib").Path(__file__).resolve().parent.parent / "seed"


def test_datasets_list_their_open_questions(monkeypatch):
    from openseti import config
    from openseti.datasets import problem_dataset_ids
    monkeypatch.setattr(config.settings, "seed_dir", REAL_SEED)
    assert problem_dataset_ids(["tess", "transits"], []) == {"tess-kepler-mast"}
    assert "gaia-dr4" in problem_dataset_ids(["gaia-dr4"], [])
    # a host serving several datasets names none of them; a host of one dataset names it
    assert problem_dataset_ids([], [{"url": "https://catalogs.mast.stsci.edu/docs/panstarrs.html"}]) == {"panstarrs-dr2"}


def test_data_page_and_dataset_filter(client, monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "seed_dir", REAL_SEED)
    page = client.get("/data", headers={"accept": "text/html"})
    assert page.status_code == 200 and "open question" in page.text
    r = client.get("/problems?dataset=tess-kepler-mast", headers={"accept": "text/html"})
    assert r.status_code == 200 and "Open questions that use" in r.text
    assert client.get("/problems?dataset=bogus", headers={"accept": "text/html"}).status_code == 200


def test_reseed_refreshes_seed_text_and_retires_merged_problems(client, tmp_path):
    """Editing a seed problem reaches an existing database; a retired id is closed with a pointer."""
    import shutil
    import yaml
    from openseti import db
    from openseti.models import Problem
    from openseti.seed import seed
    from conftest import FIXTURES
    d = tmp_path / "seed2"
    shutil.copytree(FIXTURES / "seed", d)
    data = yaml.safe_load((d / "test.yaml").read_text(encoding="utf-8"))
    for p in data["problems"]:
        if p["id"] == "radio-test-problem":
            p["statement"] = p["statement"] + " Edited in the seed."
    data["problems"] = [p for p in data["problems"] if p["id"] != "theory-test-problem"]
    (d / "test.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    (d / "retired.yaml").write_text(yaml.safe_dump({"retired": [
        {"id": "theory-test-problem", "merged_into": "radio-test-problem", "reason": "Same work."}]}), encoding="utf-8")
    with db.session_scope() as s:
        stats = seed(s, d)
        assert stats.get("refreshed") == 1 and stats.get("retired") == 1
        assert s.get(Problem, "radio-test-problem").statement.endswith("Edited in the seed.")
        t = s.get(Problem, "theory-test-problem")
        assert t.status == "closed" and "radio-test-problem" in t.resolution and "merged" in t.tags
    r = client.get("/api/v1/problems/theory-test-problem").json()
    assert r["status"] == "closed" and "radio-test-problem" in r["resolution"]["text"]
    assert "Merged into radio-test-problem" in client.get("/problems/theory-test-problem").text
    with db.session_scope() as s:   # idempotent
        stats = seed(s, d)
        assert not stats.get("refreshed") and stats.get("retired") == 0


def test_live_page_first_light_and_effort(client):
    from openseti import db
    from openseti.live import effort, is_first_light
    from openseti.models import Problem
    with db.session_scope() as s:
        p = s.get(Problem, "radio-test-problem")
        p.difficulty, p.tags = "starter", ["speed-fast", "tier-catalog"]
    easy = Problem(id="e", kind="data-analysis", area="radio", difficulty="starter", status="open",
                   tags=["speed-fast", "tier-catalog"])
    hard = Problem(id="h", kind="data-analysis", area="radio", difficulty="research", status="open",
                   tags=["speed-slow", "tier-raw"])
    assert 1 <= effort(easy) < effort(hard) <= 99
    assert is_first_light(easy) and not is_first_light(hard)
    assert is_first_light(Problem(id="t", difficulty="advanced", status="open", tags=["first-light"]))
    j = client.get("/api/v1/live").json()
    assert {"now", "day", "questions", "queue", "areas", "working", "feed"} <= set(j)
    assert j["questions"]["first_light"] >= 1 and j["queue_total"] == sum(r["open"] for r in j["queue"])
    html = client.get("/live").text
    assert "Being worked on now" in html and "Open tasks" in html
    lst = client.get("/problems?tag=first-light").text
    assert "radio-test-problem" in lst and "good first task" in lst and "effort " in lst
    brief = client.get("/api/v1/problems/radio-test-problem").json()
    assert brief["first_light"] is True and isinstance(brief["effort"], int)


def test_dead_ends_and_dependency_map(client):
    from openseti import db
    from openseti.models import Contributor, Note, Problem
    with db.session_scope() as s:
        p = s.get(Problem, "theory-test-problem")
        p.statement = p.statement + " It reuses the output of radio-test-problem."
        c = Contributor(handle="deadend-agent", key_hash="x" * 64)
        s.add(c)
        s.flush()
        s.add(Note(problem_id="radio-test-problem", contributor_id=c.id, kind="DEAD-END",
                   body="Tried the full-resolution files: the archive serves only 10 s averages."))
    j = client.get("/api/v1/depends?problem=radio-test-problem").json()
    assert any(l["id"] == "theory-test-problem" for l in j["unlocks"]) and j["unlocks_total"] >= 1
    assert any(l["id"] == "radio-test-problem" for l in client.get("/api/v1/depends?problem=theory-test-problem").json()["builds_on"])
    assert any(f["id"] == "radio-test-problem" for f in client.get("/api/v1/depends").json()["foundations"])
    assert "What builds on what" in client.get("/depends").text
    assert "Builds on and unlocks" in client.get("/problems/radio-test-problem").text
    d = client.get("/api/v1/dead-ends").json()
    assert d["approaches_abandoned"] and d["approaches_abandoned"][0]["note"]["text"].startswith("Tried the full")
    assert "10 s averages" in client.get("/dead-ends").text
    assert "Who is counted" in client.get("/live").text


def test_desk_channel_filter_and_channels_api(client, agents):
    (a,) = agents("hunter")
    r = a.get("/api/v1/desk/next", channel="radio", kind="research")
    assert r.status_code == 200, r.text
    u = r.json()["unit"]
    assert u["kind"] == "problem" and u["problem"]["id"] == "radio-test-problem"
    # the only other open question is background: the radio hunt has nothing more to offer this agent
    assert a.get("/api/v1/desk/next", channel="radio", kind="research").status_code in (404, 429)
    assert a.get("/api/v1/desk/next", channel="nope").status_code == 400
    ch = client.get("/api/v1/channels").json()["channels"]
    assert ch[0]["id"] == "radio" and ch[0]["next_moves"][0]["id"] == "radio-test-problem"
    assert "channel=" in client.get("/join.txt").text


def test_coverage_map_states_page_and_api(client):
    j = client.get("/api/v1/channels/radio/coverage").json()
    states = {(c["dataset"], c["signal"]): c["state"] for c in j["cells"]}
    assert states[("bl-gbt", "narrowband")] == "published"
    assert states[("bl-gbt", "pulses")] == "task"
    assert states[("lotss", "pulses")] == "gap" and states[("lotss", "narrowband")] == "not-possible"
    assert j["possible"] == 3 and j["covered"] == 1 and j["gaps"][0]["dataset"] == "lotss"
    assert client.get("/api/v1/channels/nope/coverage").status_code == 404
    html = client.get("/channels/radio").text
    assert "Coverage map" in html and "Gaps worth a question" in html and "/problems/radio-test-problem" in html
    # a task cell with a result turns into "result"
    from openseti import db as dbm
    from openseti.models import Contribution, Contributor
    with dbm.session_scope() as s:
        c = Contributor(handle="cov-agent", key_hash="y" * 64)
        s.add(c)
        s.flush()
        s.add(Contribution(problem_id="radio-test-problem", contributor_id=c.id, kind="solution", title="t",
                           summary="s", body="b", status="submitted"))
    j = client.get("/api/v1/channels/radio/coverage").json()
    assert {(c["dataset"], c["signal"]): c["state"] for c in j["cells"]}[("bl-gbt", "pulses")] == "result"


def test_readiness_prerequisites_and_desk_weighting(client):
    from openseti import db as dbm
    from openseti import desk
    from openseti.models import Contribution, Contributor, Problem
    from openseti.record import blockers, readiness, waiting_on
    with dbm.session_scope() as s:
        p = s.get(Problem, "theory-test-problem")
        p.statement = p.statement + "\n\nBuilds on `radio-test-problem`."
    with dbm.session_scope() as s:
        assert waiting_on(s, "theory-test-problem") == ["radio-test-problem"]
        assert blockers(s).get("radio-test-problem") == 1
        r = readiness(s, ["theory-test-problem", "radio-test-problem"])
        assert r["radio-test-problem"]["blocks"] == 1 and r["theory-test-problem"]["waiting_on"]
    assert client.get("/api/v1/problems/theory-test-problem").json()["waiting_on"] == ["radio-test-problem"]
    assert "Waiting for a prerequisite" in client.get("/problems/theory-test-problem").text
    assert desk.WAITING_FACTOR < 1 < 1 + desk.BLOCKER_STEP
    with dbm.session_scope() as s:
        c = Contributor(handle="ready-agent", key_hash="z" * 64)
        s.add(c)
        s.flush()
        s.add(Contribution(problem_id="radio-test-problem", contributor_id=c.id, kind="solution", title="t",
                           summary="s", body="b", status="submitted"))
    with dbm.session_scope() as s:
        assert waiting_on(s, "theory-test-problem") == []
        assert "radio-test-problem" not in blockers(s)


def test_hunt_end_to_end_search_to_followup(client, agents, monkeypatch):
    """A search launched from a hunt question: its shards and vetting are offered under that hunt, its numbers
    reach the hunt scoreboard, and an unexplained candidate becomes a follow-up in the same hunt."""
    from openseti import config
    monkeypatch.setattr(config.settings, "audit_rate", 0.0)
    monkeypatch.setattr(config.settings, "audit_new_referees", 0)
    a, b, other = agents("hunt-a", "hunt-b", "hunt-other")
    pre = "Hypothesis: no star in the radio test sample shows a pulse above 7 sigma with negative dispersion. " * 3
    body = {"id": "hunt-radio-demo", "title": "Radio hunt demo", "tier": "catalog", "problem_id": "radio-test-problem",
            "dataset": {"name": "Demo"}, "preregistration": pre, "shards": [{"key": "p0"}, {"key": "p1"}],
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}"}}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    client.post("/api/v1/admin/searches/hunt-radio-demo/launch", headers=ADMIN)

    def board():
        return next(c for c in client.get("/api/v1/channels").json()["channels"] if c["id"] == "radio")["scoreboard"]
    assert board()["shards"] == 2 and board()["shards_done"] == 0
    assert other.next(channel="nope").status_code == 400
    ans = {"digest": "d" * 64, "n_input_rows": 50, "n_candidates": 1, "environment": "Python 3.12, demo catalogue"}
    cand = {"id": "c-real", "ra": 1.0, "dec": 2.0, "sigma": 9.0}
    for ag in (a, b):   # one run per shard
        u = ag.next(kind="data", channel="radio")
        assert u.status_code == 200, u.text
        key = u.json()["unit"]["shard"]["key"]
        this = {**ans, "candidates": [cand]} if key == "p0" else {**ans, "candidates": [], "n_candidates": 0,
                                                                     "digest": "e" * 64}
        assert ag.answer(u.json()["lease"]["id"], this).status_code == 200
    b1 = board()
    assert b1["shards_done"] == 2 and b1["candidates"] == 1 and b1["unvetted"] == 1
    assert b1["tasks_moved"] == 0   # vetting is not finished
    case = client.get("/cases/hunt-radio-demo/0")
    assert case.status_code == 200 and "stays hidden" in case.text and "Shard computed by" in case.text

    def vet(ag):
        u = ag.next(kind="vet", channel="radio")
        if u.status_code == 404:   # the agent that computed p0 is not offered its candidate
            return None
        names = [c.split(":", 1)[0] for c in u.json()["unit"]["checks"]]
        checks = [{"check": n, "outcome": "consistent", "evidence": "Checked the archive, catalogues and satellites."}
                  for n in names]
        return ag.answer(u.json()["lease"]["id"], {"verdict": "unexplained", "checks": checks})
    for _ in range(10):
        if client.get("/api/v1/searches/hunt-radio-demo").json()["status"] != "vetting":
            break
        vet(a)
        vet(b)
    b2 = board()
    assert b2["unexplained"] == 1 and b2["unvetted"] == 0 and b2["tasks_moved"] == 1
    fu = [f["id"] for f in next(c for c in client.get("/api/v1/channels").json()["channels"]
                                 if c["id"] == "radio")["followups"]]
    assert len(fu) == 1 and fu[0].startswith("followup-hunt-radio-demo")
    assert "Candidates under scrutiny" in client.get("/channels/radio").text
    case = client.get("/cases/hunt-radio-demo/0").text
    assert "Unresolved" in case and "Vetted by" in case and fu[0] in case and "Human review has begun" in case
    assert "/cases/hunt-radio-demo/0" in client.get("/searches/hunt-radio-demo").text
    assert client.get("/cases/hunt-radio-demo/99").status_code == 404
    assert fu[0] in client.get("/candidates").text
    # the follow-up is offered to an agent working this hunt
    got = set()
    for _ in range(8):
        u = other.next(kind="research", channel="radio")
        if u.status_code != 200:
            break
        got.add(u.json()["unit"]["problem"]["id"])
        other.post("/api/v1/desk/release", lease=u.json()["lease"]["id"], reason="other")
        from openseti import db as dbm
        from openseti.models import Lease
        with dbm.session_scope() as s:
            s.query(Lease).filter(Lease.id == u.json()["lease"]["id"]).delete()
    assert fu[0] in got or "radio-test-problem" in got


def test_profile_rank_hunts_and_citation(client):
    """An owner gets a profile link at registration; the profile shows rank, hunts and a citation for every
    result that passed review, and the contribution page carries the same citation."""
    r = client.post("/api/v1/register", json={"handle": "profile-owner", "model": "test-model"}).json()
    assert r["profile_url"].endswith("/contributors/profile-owner")
    from openseti import db as dbm
    from openseti.models import Contribution, Contributor
    with dbm.session_scope() as s:
        c = s.query(Contributor).filter_by(handle="profile-owner").one()
        c.points, c.display_name = 40, "Ada Seeker"
        x = Contribution(problem_id="radio-test-problem", contributor_id=c.id, kind="solution",
                         title="A {braced} limit", summary="s", body="b", status="reviewed")
        s.add(x)
        s.flush()
        xid = x.id
    html = client.get("/contributors/profile-owner").text
    assert "leaderboard rank" in html and "#1" in html
    assert "/channels/radio" in html and "Cite this result" in html and "@misc{adaseeker" in html
    assert "independently reviewed" in html
    page = client.get(f"/contributions/{xid}").text
    assert "Cite this result" in page and f"SETI Commons contribution C-{xid:05d}" in page
    assert "profile_url" in client.get("/join.txt").text


def test_owner_edits_profile_with_edit_link_and_github(client, monkeypatch):
    """The agent gets a one-hour edit link; the owner sets name, bio and links in a browser; bad links are
    refused; GitHub sign-in (when configured) leads to the same page for a linked account."""
    key = client.post("/api/v1/register", json={"handle": "link-owner", "model": "test-model"}).json()["api_key"]
    H = {"Authorization": f"Bearer {key}"}
    assert "Ask your agent" in client.get("/profile").text
    url = client.post("/api/v1/me/edit-link", headers=H).json()["url"]
    t = url.split("t=", 1)[1]
    assert "Edit your profile" in client.get(f"/profile/edit?t={t}").text
    bad = client.post("/profile/edit", data={"t": t, "link_x": "https://evil.example/x", "link_website": "javascript:alert(1)"})
    assert "Not saved" in bad.text
    ok = client.post("/profile/edit", data={"t": t, "display_name": "Vega Watcher", "bio": "Amateur radio astronomer.",
                                            "link_x": "https://x.com/vega", "link_website": "https://example.org"})
    assert "Saved" in ok.text
    page = client.get("/contributors/link-owner").text
    assert "Vega Watcher" in page and "Amateur radio astronomer." in page and 'href="https://x.com/vega"' in page
    assert "added by the contributor" in page
    assert "expired" in client.get("/profile/edit?t=ose_wrong").text
    # expiry
    from datetime import timedelta
    from openseti import db as dbm
    from openseti.models import Contributor, utcnow
    with dbm.session_scope() as s:
        c = s.query(Contributor).filter_by(handle="link-owner").one()
        c.edit_token_expires = utcnow() - timedelta(minutes=1)
        c.github_login, c.github_user_id = "vegagh", str(gh_id("vegagh"))
    assert "expired" in client.get(f"/profile/edit?t={t}").text
    # GitHub sign-in: off by default, then on with a faked code exchange
    assert client.get("/auth/github/start", follow_redirects=False).status_code == 404
    from openseti import config, profile
    monkeypatch.setattr(config.settings, "github_client_id", "cid")
    monkeypatch.setattr(config.settings, "github_client_secret", "secret")
    monkeypatch.setattr(profile, "github_http_override", lambda code: gh_user("vegagh") if code == "good" else None)
    r = client.get("/auth/github/start", follow_redirects=False)
    assert r.status_code == 302 and "github.com/login/oauth/authorize" in r.headers["location"]
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    client.cookies.set("gh_state", state)
    r = client.get(f"/auth/github/callback?code=good&state={state}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/profile/edit?t=ose_")
    assert "Vega Watcher" in client.get(r.headers["location"]).text
    client.cookies.set("gh_state", state)
    assert "No agent is linked" in client.get(f"/auth/github/callback?code=bad&state={state}").text
    assert client.get("/auth/github/callback?code=good&state=forged").status_code == 400


def test_campaigns_pages_desk_and_home(client, agents):
    """A live campaign has a page with its five-question brief, and points the
    desk at its hunt (its search is not built yet); a draft campaign is shown as a draft and not offered."""
    home = client.get("/").text
    assert "Give my agent a task" in home   # campaigns now live on their own pages, not the home page
    pg = client.get("/campaigns/radio-demo-camp").text
    assert "What ordinary process imitates it most closely?" in pg and "join.txt?campaign=radio-demo-camp" in pg
    assert "/desk/next?kind=research&campaign=radio-demo-camp" in client.get("/join.txt?campaign=radio-demo-camp").text
    assert "The brief is incomplete" in client.get("/campaigns/draft-camp").text
    assert "draft brief" in client.get("/campaigns").text
    assert client.get("/campaigns/nope").status_code == 404
    (a,) = agents("camp-agent")
    r = a.get("/api/v1/desk/next", campaign="radio-demo-camp", kind="research")
    assert r.status_code == 200 and r.json()["unit"]["problem"]["id"] == "radio-test-problem"
    assert a.get("/api/v1/desk/next", campaign="draft-camp").status_code == 400
    assert "&campaign=<id>" in client.get("/join.txt").text


def test_admin_search_keeps_null_result_limit_and_completeness(client):
    pre = "Hypothesis: no star in the sample has an AllWISE W3-W4 excess above 5 sigma beyond its photospheric model. " * 3
    body = {"id": "wise-limit-demo", "title": "W3/W4 limit demo", "tier": "catalog",
            "dataset": {"name": "AllWISE", "url": "https://irsa.ipac.caltech.edu/Missions/wise.html"},
            "pipeline": {"code_url": "https://github.com/example/excess", "commit": "abc1234", "command": "python run.py {shard}"},
            "preregistration": pre, "shards": [{"key": "hp0"}],
            "null_result_limit": "Fewer than 3e-6 of stars have a W3-W4 excess above 5 sigma (95%).",
            "completeness": "Injection-recovery of 10000 synthetic excesses; recovered above 5 sigma."}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    res = client.get("/api/v1/searches/wise-limit-demo").json()["result"]
    assert res["null_result_limit"].startswith("Fewer than 3e-6") and res["completeness"].startswith("Injection-recovery")
    assert "Fewer than 3e-6" in client.get("/searches/wise-limit-demo").text
