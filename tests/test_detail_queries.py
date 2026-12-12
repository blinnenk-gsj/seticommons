"""Bound detail-page reads without caching mutable work, visibility or caller-specific fields."""
from contextlib import contextmanager

from sqlalchemy import event

from openseti import db, targets
from openseti.models import Problem
from test_targets import sclient  # noqa: F401


@contextmanager
def _selects():
    queries = []
    engine = db.engine()

    def record(conn, cursor, sql, parameters, context, executemany):
        if sql.lstrip().upper().startswith("SELECT"):
            queries.append(" ".join(sql.lower().split()))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield queries
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_star_task_skips_the_global_graph_and_fetches_papers_once(sclient):
    pid = "t-acc-111"
    refs = ["gamma2020followup", "alpha2017search", "gamma2020followup"]
    with db.session_scope() as session:
        p = session.get(Problem, pid)
        p.references = [*refs, "missing-ref"]
        p.target_paper_id = "delta1961equation"
    for base in ("/problems/", "/api/v1/problems/"):
        with _selects() as sql:
            response = sclient.get(base + pid)
        assert response.status_code == 200
        assert not any("max(problems.updated_at)" in q for q in sql)
        queries = [q for q in sql if " from papers " in q]
        assert len(queries) == 1, (base, queries)
    body = response.json()
    assert [p["id"] for p in body["references"]] == refs
    assert body["target_paper"]["id"] == "delta1961equation"
    assert "UNTRUSTED" in body["references"][0]["title"]["begin"]
    assert body["waiting_on"] == [] and body["dependencies"]["unlocks_total"] == 0


def test_regular_detail_reuses_a_graph_and_refreshes_between_requests(sclient):
    pid = "radio-test-problem"
    with db.session_scope() as session:
        session.get(Problem, pid).statement = "Builds on `theory-test-problem`"
    with _selects() as sql:
        body = sclient.get("/api/v1/problems/" + pid).json()
    assert sum("max(problems.updated_at)" in q for q in sql) <= 1
    assert body["waiting_on"] == ["theory-test-problem"]
    assert "theory-test-problem" in {x["id"] for x in body["dependencies"]["builds_on"]}
    with db.session_scope() as session:
        session.get(Problem, "theory-test-problem").status = "held"
    after = sclient.get("/api/v1/problems/" + pid).json()
    assert not after["waiting_on"] and not after["dependencies"]["builds_on"]


def test_single_star_looks_up_exact_keys_and_responds_to_new_holds(sclient):
    for path in ("/stars/111", "/api/v1/stars/111"):
        with _selects() as sql:
            response = sclient.get(path)
        assert "t-acc-111" in response.text and "t-flash-111" in response.text
        assert not any("problems.id like " in q for q in sql)
    with db.session_scope() as session:
        session.get(Problem, "t-acc-111").status = "held"
    for path in ("/stars/111", "/api/v1/stars/111"):
        page = sclient.get(path).text
        assert "t-acc-111" not in page and "t-flash-111" in page
    with db.session_scope() as session:
        summaries = targets.family_counts(session, targets.families())
        previous = targets.progress(session)
        for fid, row in summaries.items():
            assert all(row[key] == previous[fid][key] for key in ("total", "done", "working"))
