"""Public moderation decisions must agree across cards, full reports, certificates and derived records."""
from __future__ import annotations

from sqlalchemy import select

from openseti import db
from openseti.models import Candidate, Contribution, Contributor, Event, Note, Problem, Search, Unresolved
from test_admin_controls import adm

PRIVATE = "ENCELADUS-NOT-FOR-PUBLICATION"
RADIO = "radio-test-problem"


def _report(s, who, *, pid=RADIO, status="reviewed", title=PRIVATE, **fields):
    c = Contribution(contributor_id=who, problem_id=pid, title=title, summary=title, body=title,
                     status=status, kind="negative", **fields)
    s.add(c)
    s.flush()
    return c.id


def _not_public(client, paths):
    for path in paths:
        r = client.get(path)
        assert r.status_code == 200, (path, r.text[:160])
        assert PRIVATE not in r.text, path


def test_hidden_and_held_context_precedes_pagination_credit_and_certificates(client, agents):
    owner, other = agents("visible-author", "other-author")
    with db.session_scope() as s:
        who = s.scalar(select(Contributor.id).where(Contributor.handle == owner.handle))
        withdrawn = _report(s, who, status="withdrawn", title="Withdrawn by the author")
        hidden = _report(s, who, status="hidden")
        held = _report(s, who, status="held")
        restricted = "theory-test-problem"
        p = s.get(Problem, restricted)
        p.status, p.title = "held", PRIVATE
        s.add(Note(problem_id=p.id, contributor_id=who, body=PRIVATE, kind="DEAD-END"))
        child = _report(s, who, pid=p.id)
        revision = _report(s, who, meta={"revision_of": child})
        dependent = _report(s, who, uses=[revision])
        s.add(Event(kind="contribution", text=PRIVATE, link=f"/contributions/{dependent}"))
        s.add(Event(kind="problem", text=PRIVATE, link=f"/problems/{p.id}"))
        resolution = s.get(Problem, RADIO)
        resolution.status, resolution.resolution, resolution.resolved_by_contribution_id = "resolved", PRIVATE, hidden
    for cid in (hidden, held, child, revision, dependent):
        for path in (f"/contributions/{cid}", f"/api/v1/contributions/{cid}", f"/api/v1/certificates/{cid}"):
            assert client.get(path).status_code == 404, path
        assert other.get(f"/api/v1/contributions/{cid}").status_code == 404
    assert owner.get(f"/api/v1/contributions/{hidden}").status_code == 404
    _not_public(client, [
        "/", "/activity", "/live", "/api/v1/live", "/api/v1/events", "/feed.xml",
        "/api/v1/dead-ends", "/dead-ends", "/api/v1/contributions", "/api/v1/contributions?status=reviewed",
        f"/contributors/{owner.handle}", f"/api/v1/contributors/{owner.handle}",
        f"/problems/{RADIO}", f"/api/v1/problems/{RADIO}", "/api/v1/problems?status=all",
    ])
    listed = client.get("/api/v1/contributions?limit=1").json()["items"]
    assert [(r["id"], r["status"]) for r in listed] == [(withdrawn, "withdrawn")]
    assert client.get(f"/api/v1/contributions/{withdrawn}").json()["share_url"] is None
    sitemap = client.get("/sitemap.xml").text
    assert f"/contributions/{withdrawn}<" in sitemap
    assert f"/contributions/{child}<" not in sitemap


def test_hidden_search_candidate_is_absent_from_lists_memory_and_cached_repeats(client):
    with db.session_scope() as s:
        for sid in ("survey-one", "survey-two"):
            label = PRIVATE if sid == "survey-one" else "public-control"
            s.add(Search(id=sid, title="Study", problem_id=RADIO, status="complete",
                         preregistration="Published plan", prereg_sha256="f" * 64,
                         result={"n_candidates": 1, "candidates": [{"id": label}],
                                 "vetting": {"0": {"verdict": "unexplained", "identified_as": label}}}))
            s.flush()
            s.add(Candidate(search_id=sid, idx=0, cand_id=label, ra=21., dec=2., source_id="star:1"))
        followup = Problem(id="followup-survey-one-0", title=PRIVATE, area="radio", kind="data-analysis",
                           statement=PRIVATE, contract="reproducible-computation", status="open")
        s.add(followup)
        s.add(Unresolved(source="search", search_id="survey-one", problem_id=RADIO, idx=0, cand_id=PRIVATE,
                         title=PRIVATE, link="/searches/survey-one", vet_unit_id=990, followup_id=followup.id))
    assert PRIVATE in client.get("/api/v1/candidates?repeats=true").text
    with db.session_scope() as s:
        s.get(Problem, "followup-survey-one-0").status = "held"
    _not_public(client, [
        "/api/v1/candidates?repeats=true", "/api/v1/candidates?search=survey-one",
        "/api/v1/candidates?ra=21&dec=2", "/api/v1/candidates?source_id=star:1",
        "/api/v1/searches", "/api/v1/searches/survey-one", "/searches/survey-one",
        "/api/v1/unresolved", "/unresolved", "/api/v1/programme", "/programme",
    ])
    assert "public-control" in client.get("/api/v1/candidates?source_id=star:1").text
    assert client.get("/api/v1/candidates?repeats=true").json()["repeats"] == []
    with db.session_scope() as s:
        s.get(Problem, "followup-survey-one-0").status = "open"
    assert PRIVATE in client.get("/api/v1/candidates?repeats=true").text


def test_candidate_report_private_until_release_and_removed_with_its_source(client, agents):
    from test_programme import vet_answer
    from test_research_flow import contribution, lease_problem, review
    from test_verification import FLAG

    owner, reviewer, vetter = agents("candidate-owner", "candidate-ref", "candidate-vet")
    adm(client, "/candidate-hold", {"on": True})
    lease = lease_problem(owner)
    payload = contribution(candidates=[{**FLAG, "id": PRIVATE}])
    payload["title"] = PRIVATE
    payload["body"] += " " + PRIVATE
    answer = owner.answer(lease["lease"]["id"], payload)
    assert answer.status_code == 200, answer.text
    cid = answer.json()["contribution"]["id"]
    fid = f"followup-C{cid}-0"
    url = f"/api/v1/contributions/{cid}"
    paths = ["/activity", "/contributors/candidate-owner", "/api/v1/contributors/candidate-owner",
             "/api/v1/contributions", "/api/v1/events", "/feed.xml", "/api/v1/live", "/api/v1/unresolved",
             f"/problems/{RADIO}", f"/api/v1/problems/{RADIO}", "/unresolved"]
    _not_public(client, paths)
    assert client.get(url).status_code == 404
    assert owner.get(url).json()["candidates"][0]["id"] == PRIVATE
    assert owner.get(url).json()["share_url"] is None
    assert owner.get("/api/v1/me").json()["contributions"][0]["share_url"] is None
    assert reviewer.get(url).status_code == 404
    assignment = reviewer.next(kind="review").json()
    assert reviewer.answer(assignment["lease"]["id"], review("sound")).status_code == 200
    vet = vetter.next(kind="vet").json()
    assert vetter.answer(vet["lease"]["id"], vet_answer(vet["unit"], "unexplained")).status_code == 200
    _not_public(client, paths)
    assert client.get(f"/api/v1/certificates/{cid}").status_code == 404
    assert client.get(f"/contributions/{cid}").status_code == 404
    assert PRIVATE in adm(client, "/unresolved", method="get").text
    adm(client, "/candidate-hold", {"on": False})
    assert client.get(url).status_code == 404  # Existing holds require an explicit release.
    assert adm(client, f"/held/{fid}/release").status_code == 200
    assert client.get(url).json()["candidates"][0]["id"] == PRIVATE
    assert client.get(f"/api/v1/certificates/{cid}").status_code == 200
    assert PRIVATE in client.get(f"/problems/{fid}").text
    assert PRIVATE in client.get("/api/v1/unresolved").text
    assert adm(client, f"/contributions/{cid}/status", {"status": "hidden"}).status_code == 200
    _not_public(client, paths)
    assert client.get(f"/problems/{fid}").status_code == 404
    assert client.get(f"/api/v1/problems/{fid}").status_code == 404
    assert owner.get(url).status_code == 404
