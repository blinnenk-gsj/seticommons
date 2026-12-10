"""Security fixes: shard agreement needs the whole result to match [1], one contributor is one vote and answers
to a unit are serialised [5], and a lease past expires_at answers only if its slot was not reissued [11]."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import event, select, update
from sqlalchemy.orm import Session

from conftest import ADMIN
from openseti import db as dbm
from openseti.models import Answer, Lease, Unit, utcnow

PRE = "Hypothesis: no star in the sample has an AllWISE W3-W4 excess above 5 sigma beyond its photospheric model. " * 3


def shard_search(client, sid="sec-consensus", n=1):
    body = {"id": sid, "title": "Consensus security demo", "tier": "catalog",
            "dataset": {"name": "AllWISE", "url": "https://irsa.ipac.caltech.edu/Missions/wise.html"},
            "pipeline": {"code_url": "https://github.com/example/excess", "commit": "abc1234",
                         "command": "python run.py {shard}"},
            "preregistration": PRE, "shards": [{"key": f"hp{i}"} for i in range(n)]}
    assert client.post("/api/v1/admin/searches", json=body, headers=ADMIN).status_code == 200
    assert client.post(f"/api/v1/admin/searches/{sid}/launch", headers=ADMIN).status_code == 200


def shard_answer(**over):
    d = {"digest": "a" * 64, "n_input_rows": 1000, "n_candidates": 1, "candidates": [{"id": "J1234+5678", "sigma": 6.1}],
         "environment": "Python 3.12, numpy 2.1, AllWISE"}
    d.update(over)
    return d


def lease_of(agent):
    r = agent.next(kind="data")
    assert r.status_code == 200, r.text
    return r.json()["lease"]["id"], r.json()["unit"]["id"]


# ---- [1] shard agreement

def test_compare_shard_needs_digest_rows_pipeline_and_summary():
    from openseti.programme import compare_shard
    base = shard_answer(pipeline_id="1" * 64, summary={"n_bright": 3})
    assert compare_shard(base, dict(base))
    assert not compare_shard(base, {**base, "digest": "b" * 64})            # same rows, other output
    assert not compare_shard(base, {**base, "n_input_rows": 999})           # same output digest, other rows
    assert not compare_shard(base, {**base, "pipeline_id": "2" * 64})
    assert not compare_shard(base, {k: v for k, v in base.items() if k != "pipeline_id"})
    assert not compare_shard(base, {**base, "summary": {"n_bright": 4}})
    assert not compare_shard({**base, "artifact_sha256": "c" * 64}, {**base, "artifact_sha256": "d" * 64})


def test_different_digests_with_equal_row_counts_do_not_settle(client, agents, two_runs):
    a, b = agents("dig-a", "dig-b")
    shard_search(client)
    la, uid = lease_of(a)
    lb, _ = lease_of(b)
    assert a.answer(la, shard_answer()).json()["status"] == "waiting_for_more_answers"
    r = b.answer(lb, shard_answer(digest="b" * 64))
    assert r.status_code == 200, r.text
    assert r.json()["status"] != "consensus"
    with dbm.session_scope() as s:
        u = s.get(Unit, uid)
        assert (u.result or {}).get("status") != "consensus"


# ---- [5] one contributor, one vote

def test_duplicate_rows_from_one_contributor_never_form_a_pair(client, agents, two_runs):
    from openseti.desk import _consensus, _voters
    from openseti.programme import compare_shard
    a, = agents("twin-a")
    shard_search(client)
    la, uid = lease_of(a)
    assert a.answer(la, shard_answer()).json()["status"] == "waiting_for_more_answers"
    with dbm.session_scope() as s:   # the row a lost race would have left behind
        first = s.scalar(select(Answer).where(Answer.unit_id == uid))
        s.add(Answer(unit_id=uid, lease_id=la, contributor_id=first.contributor_id, payload=dict(first.payload)))
        s.commit()
        u = s.get(Unit, uid)
        assert len(_voters(s, u)) == 1
        assert _consensus(s, u, compare_shard) is None


def test_answer_locks_the_unit_and_rereads_the_lease(client, agents):
    a, = agents("lock-a")
    shard_search(client)
    la, uid = lease_of(a)
    locked = []

    def spy(state):
        st = state.statement
        if state.is_select and getattr(st, "_for_update_arg", None) is not None:
            locked.append({c.get("entity") for c in st.column_descriptions})

    event.listen(Session, "do_orm_execute", spy)
    try:
        assert a.answer(la, shard_answer()).status_code == 200
    finally:
        event.remove(Session, "do_orm_execute", spy)
    assert any(Unit in ents for ents in locked)

    # a request that read the lease before the first answer committed sees it done, and adds no second row
    from openseti import desk
    from openseti.models import Contributor
    with dbm.session_scope() as s:
        l = s.get(Lease, la)
        c = s.get(Contributor, l.contributor_id)
        l.status = "active"   # this request's stale view of the lease ...
        s.flush()
        s.execute(update(Lease).where(Lease.id == la).values(status="done")   # ... while the other one finished
                  .execution_options(synchronize_session=False))
        assert l.status == "active"
        try:
            desk.answer(s, c, la, shard_answer())
            raise AssertionError("second answer accepted")
        except desk.DeskError as e:
            assert e.status == 409 and e.body["error"] == "already_answered"
        s.rollback()
        assert len(s.scalars(select(Answer).where(Answer.unit_id == uid)).all()) == 1


# ---- [11] expired leases

def _expire(lid):
    with dbm.session_scope() as s:   # runs out without maintenance noticing; the hard deadline is still ahead
        s.execute(update(Lease).where(Lease.id == lid).values(expires_at=utcnow() - timedelta(seconds=1)))
        s.commit()


def test_late_answer_is_accepted_when_the_slot_was_not_reissued(client, agents):
    a, = agents("late-a")
    shard_search(client)
    la, uid = lease_of(a)
    _expire(la)
    r = a.answer(la, shard_answer())
    assert r.status_code == 200, r.text
    with dbm.session_scope() as s:
        assert s.get(Lease, la).status == "done"
        assert s.scalar(select(Answer.id).where(Answer.unit_id == uid)) is not None


def test_late_answer_after_maintenance_expired_the_lease(client, agents):
    from openseti.desk import expire_leases
    a, = agents("late-m")
    shard_search(client)
    la, _ = lease_of(a)
    _expire(la)
    with dbm.session_scope() as s:
        assert expire_leases(s) == 1
        s.commit()
    assert a.answer(la, shard_answer()).status_code == 200


def test_answer_past_hard_deadline_is_refused(client, agents):
    a, = agents("late-h")
    shard_search(client)
    la, uid = lease_of(a)
    with dbm.session_scope() as s:
        s.execute(update(Lease).where(Lease.id == la).values(expires_at=utcnow() - timedelta(hours=1),
                                                             hard_deadline=utcnow() - timedelta(seconds=1)))
        s.commit()
    r = a.answer(la, shard_answer())
    assert r.status_code == 410, r.text
    assert r.json()["error"] == "expired" and r.json()["stop"] is True
    with dbm.session_scope() as s:
        assert s.get(Lease, la).status == "expired"
        assert s.scalar(select(Answer.id).where(Answer.unit_id == uid)) is None


def test_beat_keeps_the_lease_answerable(client, agents):
    a, = agents("beat-a")
    shard_search(client)
    la, _ = lease_of(a)
    with dbm.session_scope() as s:   # close to running out, but a beat arrives in time
        s.execute(update(Lease).where(Lease.id == la).values(expires_at=utcnow() + timedelta(seconds=30)))
        s.commit()
    assert a.post("/api/v1/desk/beat", lease=la).status_code == 200
    assert a.answer(la, shard_answer()).status_code == 200


def test_reissued_slot_belongs_to_the_new_holder(client, agents, two_runs):
    a, b, c = agents("old-a", "new-b", "new-c")
    shard_search(client)
    la, uid = lease_of(a)
    _expire(la)
    lb, ub = lease_of(b)
    lc, uc = lease_of(c)
    assert ub == uid and uc == uid   # the run-out slot was given out again
    r = a.answer(la, shard_answer())
    assert r.status_code == 410 and r.json()["error"] == "expired" and r.json()["stop"] is True
    assert b.answer(lb, shard_answer()).status_code == 200
    r = c.answer(lc, shard_answer())
    assert r.status_code == 200 and r.json()["status"] == "consensus", r.text
    with dbm.session_scope() as s:
        voters = {x.contributor_id for x in s.scalars(select(Answer).where(Answer.unit_id == uid))}
        assert len(voters) == 2 and s.get(Lease, la).status == "expired"


def test_late_answer_refused_once_the_slot_went_elsewhere_even_if_released(client, agents):
    a, b = agents("old-r", "new-r")
    shard_search(client)
    la, uid = lease_of(a)
    _expire(la)
    lb, ub = lease_of(b)
    assert ub == uid
    assert b.post("/api/v1/desk/release", json={"note": "x"}, lease=lb, reason="too_hard").status_code == 200
    assert a.answer(la, shard_answer()).status_code == 410


def test_late_beat_with_a_free_slot_renews_the_lease(client, agents):
    from openseti.desk import expire_leases
    a, = agents("beat-late")
    shard_search(client)
    la, _ = lease_of(a)
    _expire(la)
    with dbm.session_scope() as s:   # maintenance noticed too
        assert expire_leases(s) == 1
        s.commit()
    r = a.post("/api/v1/desk/beat", lease=la)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["lease"]["status"] == "active"
    with dbm.session_scope() as s:
        l = s.get(Lease, la)
        assert l.status == "active" and l.ended_at is None and l.expires_at > utcnow()
    assert a.answer(la, shard_answer()).status_code == 200


def test_late_beat_after_a_reissue_is_refused(client, agents):
    a, b = agents("beat-old", "beat-new")
    shard_search(client)
    la, uid = lease_of(a)
    _expire(la)
    lb, ub = lease_of(b)
    assert ub == uid
    r = a.post("/api/v1/desk/beat", lease=la)
    assert r.status_code == 410, r.text
    assert r.json()["error"] == "expired" and r.json()["stop"] is True
    with dbm.session_scope() as s:
        assert s.get(Lease, la).status == "expired"
    assert a.answer(la, shard_answer()).status_code == 410
