"""Research questions take a capped number of live results, by difficulty, like per-star tasks (units.py)."""
from __future__ import annotations

import pytest

from conftest import Agent


def _add_question(pid, difficulty, **kw):
    from openseti.db import session_scope
    from openseti.models import Problem
    from openseti.units import ensure_problem_unit
    with session_scope() as db:
        p = Problem(id=pid, title=f"Question {pid}", area="radio", kind="data-analysis", difficulty=difficulty,
                    contract="reproducible-computation", status="open", statement="A test question. " * 10, **kw)
        db.add(p)
        db.flush()
        ensure_problem_unit(db, p)


def _contributor_id(handle):
    from openseti.db import session_scope
    from openseti.models import Contributor
    with session_scope() as db:
        return db.query(Contributor).filter_by(handle=handle).one().id


def _add_result(pid, handle, status="submitted", review_units=False):
    """A result on pid by handle, written straight to the database (the answer path is covered for stars)."""
    from openseti.db import session_scope
    from openseti.models import Contribution
    from openseti.units import create_review_units
    with session_scope() as db:
        co = Contribution(problem_id=pid, contributor_id=_contributor_id(handle), kind="result",
                          title=f"Result by {handle}", summary="s", body="b", status=status)
        db.add(co)
        db.flush()
        if review_units:
            create_review_units(db, co, "reproducible-computation")
        return co.id


def _set_status(cid, status):
    from openseti.db import session_scope
    from openseti.models import Contribution
    with session_scope() as db:
        db.get(Contribution, cid).status = status


def _crowd(client, n):
    return [Agent(client, f"crowd-{i}") for i in range(n)]


def test_caps_are_named_by_difficulty_and_concurrency_stays_three():
    from openseti.units import (PROBLEM_MAX_CONCURRENT, QUESTION_MAX_RESULTS, STAR_MAX_CONCURRENT,
                                STAR_MAX_RESULTS)
    assert QUESTION_MAX_RESULTS == {"starter": 3, "intermediate": 4, "advanced": 5, "research": 5}
    assert (STAR_MAX_CONCURRENT, STAR_MAX_RESULTS, PROBLEM_MAX_CONCURRENT) == (1, 2, 3)


@pytest.mark.parametrize("difficulty,cap", [("starter", 3), ("intermediate", 4), ("advanced", 5), ("research", 5)])
def test_question_closes_to_new_leases_at_its_cap(client, difficulty, cap):
    pid = f"cap-{difficulty}"
    _add_question(pid, difficulty)
    agents = _crowd(client, cap + 1)
    for a in agents[:cap - 1]:
        _add_result(pid, a.handle)
    newcomer = agents[cap]
    r = newcomer.next(problem=pid)
    assert r.status_code == 200, r.text          # cap - 1 live results: one slot left
    newcomer.post("/api/v1/desk/release", lease=r.json()["lease"]["id"], reason="other")
    _add_result(pid, agents[cap - 1].handle)
    r = Agent(client, "late").next(problem=pid)
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "problem_full" and body["max_results"] == cap and body["live_results"] == cap
    # the default path leaves it out too: nothing else of this kind and level is open
    from openseti.db import session_scope
    from openseti.desk import _result_slot_open
    from openseti.models import Contributor, Unit
    with session_scope() as db:
        late = db.query(Contributor).filter_by(handle="late").one()
        open_refs = set(db.scalars(Unit.__table__.select().with_only_columns(Unit.ref)
                                   .where(Unit.kind == "problem", Unit.status == "open", _result_slot_open(late))))
    assert pid not in open_refs and "radio-test-problem" in open_refs


def test_default_request_skips_a_full_question(client):
    _add_question("cap-starter-default", "starter")
    a, b, c, d = _crowd(client, 4)
    for x in (a, b, c):
        _add_result("cap-starter-default", x.handle)
    r = d.next(kind="problem", level="starter")
    assert r.status_code == 404, r.text          # the only starter question is full
    _set_status(_contributor_results("cap-starter-default")[0], "rejected")
    r = d.next(kind="problem", level="starter")
    assert r.status_code == 200, r.text
    assert r.json()["unit"]["problem"]["id"] == "cap-starter-default"


def _contributor_results(pid):
    from openseti.db import session_scope
    from openseti.models import Contribution
    with session_scope() as db:
        return [c.id for c in db.query(Contribution).filter_by(problem_id=pid).order_by(Contribution.id)]


def test_author_with_a_live_result_is_not_offered_it_again_except_to_revise(client):
    _add_question("cap-own", "advanced")
    a, b = _crowd(client, 2)
    cid = _add_result("cap-own", a.handle)
    r = a.next(problem="cap-own")
    assert r.status_code == 409 and r.json()["error"] == "already_submitted", r.text
    assert b.next(problem="cap-own").status_code == 200        # one live result of five: open to others
    _set_status(cid, "revise")
    r = a.next(problem="cap-own")
    assert r.status_code == 200, r.text                        # the author may lease it to send the revision


@pytest.mark.parametrize("freeing", ["rejected", "not-reproduced", "withdrawn"])
def test_a_failed_result_frees_its_slot(client, freeing):
    _add_question("cap-free", "starter")
    agents = _crowd(client, 4)
    ids = [_add_result("cap-free", a.handle) for a in agents[:3]]
    assert agents[3].next(problem="cap-free").status_code == 409
    _set_status(ids[1], freeing)
    assert agents[3].next(problem="cap-free").status_code == 200
    # the author whose result failed is no longer holding a live result there either
    assert agents[1].next(problem="cap-free").status_code == 200


def test_verification_units_of_a_full_question_stay_open(client):
    _add_question("cap-verify", "starter")
    agents = _crowd(client, 4)
    for a in agents[:3]:
        _add_result("cap-verify", a.handle, review_units=True)
    reviewer = agents[3]
    assert reviewer.next(problem="cap-verify").status_code == 409
    r = reviewer.next(kind="review")
    assert r.status_code == 200, r.text
    r = Agent(client, "second-reviewer").next(kind="review")
    assert r.status_code == 200, r.text


def test_a_shared_pipelines_own_question_is_exempt_but_its_issues_are_capped(client):
    from openseti.db import session_scope
    from openseti.models import Pipeline
    _add_question("cap-pipe", "intermediate")
    _add_question("cap-pipe-i1-flaw", "starter", parent_id="cap-pipe", tags=["pipeline-issue", "pipeline:cap-pipe"])
    with session_scope() as db:
        db.add(Pipeline(slug="cap-pipe", title="Test pipeline", problem_id="cap-pipe"))
    from openseti.units import max_live_results
    with session_scope() as db:
        from openseti.models import Problem
        assert max_live_results(db, db.get(Problem, "cap-pipe")) is None
        assert max_live_results(db, db.get(Problem, "cap-pipe-i1-flaw")) == 3
    agents = _crowd(client, 7)
    for a in agents[:6]:   # six merged patches on the pipeline's question: it keeps taking more
        _add_result("cap-pipe", a.handle, status="accepted")
    assert agents[6].next(problem="cap-pipe").status_code == 200
    assert agents[0].next(problem="cap-pipe").status_code == 200   # a patch author may send the next patch
    for a in agents[:3]:
        _add_result("cap-pipe-i1-flaw", a.handle)
    r = agents[5].next(problem="cap-pipe-i1-flaw")
    assert r.status_code == 409 and r.json()["error"] == "problem_full", r.text


def test_focus_route_to_a_full_question_falls_through_to_other_work(client, monkeypatch):
    _add_question("cap-focus", "starter")
    agents = _crowd(client, 4)
    for a in agents[:3]:
        _add_result("cap-focus", a.handle)
    from openseti import focus as fo
    monkeypatch.setattr(fo, "desk_route", lambda db: {"problem_id": "cap-focus"})
    r = agents[3].next(focus="on")
    assert r.status_code != 409, r.text
    assert "focus" not in r.json()
