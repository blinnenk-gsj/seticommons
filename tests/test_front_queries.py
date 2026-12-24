"""Regression checks for the home and desk read paths without relying on wall-clock timing."""
from contextlib import contextmanager

from sqlalchemy import event, select
from starlette.requests import Request

from openseti import browse, controls, db, studies, tracks, web
from openseti.models import Contribution, Lease, Paper, Problem, Unit
from openseti.visibility import public
from test_research_flow import contribution, lease_problem

RADIO = "radio-test-problem"


@contextmanager
def _queries(session):
    connection = session.connection()
    seen = []

    def record(_conn, _cursor, sql, *_):
        seen.append(sql)

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(connection, "before_cursor_execute", record)


def _request(path):
    return Request({"type": "http", "method": "GET", "scheme": "http", "path": path, "root_path": "",
                    "headers": [], "server": ("testserver", 80), "query_string": b""})


def _curated(monkeypatch):
    monkeypatch.setattr(studies, "catalogue", lambda: [{
        "channel": "radio", "name": "Survey", "headline": "Which stars?", "summary": "Compare coverage.",
        "open": "What remains?", "steps": [{"id": RADIO, "stage": "evidence", "label": "Compare studies"}],
        "reading": [{"id": "alpha2017search", "role": "Survey", "why": "Check the sample."}],
    }])


def test_home_uses_visible_case_and_only_the_counts_it_displays(client, monkeypatch):
    _curated(monkeypatch)
    with db.session_scope() as session:
        session.get(Problem, RADIO).statement = "Read [[alpha2017search]]."
        session.get(Paper, "gamma2020followup").kind = "commentary"
        session.get(Paper, "delta1961equation").context = True
    with db.session_scope() as session:
        expected = browse.source_counts(session)["research"]
        with _queries(session) as seen:
            response = web.explore(_request("/explore"), db=session)
        assert len(seen) <= 18, seen
        assert not any("pipeline_versions" in sql for sql in seen)
        assert not any("acceptance_criteria" in sql or "search_parameters" in sql for sql in seen)
        assert response.context["measured"]["papers"] == expected
        assert response.context["channel_totals"]["radio"] == 1
        assert f"join.txt?problem={RADIO}" in response.body.decode()
        assert "/papers/alpha2017search" in response.body.decode()
        assert session.scalar(select(Lease.id)) is None
        session.get(Problem, RADIO).status = "held"
    # Recheck with a separate request. No featured question or prompt survives a moderation change.
    with db.session_scope() as session:
        response = web.explore(_request("/explore"), db=session)
        assert response.context["channel_totals"]["radio"] == 0
        assert response.context["featured"] is None
        assert RADIO not in response.body.decode()


def test_desk_counts_match_individual_previews_without_loading_examples(client, agents, monkeypatch):
    _curated(monkeypatch)
    (owner,) = agents("desk-query-test")

    def compare():
        with db.session_scope() as session:
            # A hold adds dependency checks shared by all public readers in the request.
            public(session)
            with _queries(session) as seen:
                result = tracks.menu(session)
            assert len(seen) <= 2, seen
            assert all("papers.title" not in sql and "problems.title" not in sql for sql in seen)
            for name, item in result.items():
                single = tracks.preview(session, name)
                for key in ("track", "paused", "open_units", "prompt"):
                    assert item[key] == single[key], (name, key)
            return result

    with db.session_scope() as session:
        with _queries(session) as seen:
            page = web.volunteer_desk(_request("/desk"), db=session)
        assert len(seen) <= 9, seen
        assert page.context["selected"]["track"] == "compare"
        session.scalar(select(Unit).where(Unit.kind == "problem", Unit.ref == RADIO)).max_concurrent = 1
    lease = lease_problem(owner)["lease"]["id"]
    assert compare()["compare"]["open_units"] == 0
    result = owner.answer(lease, contribution(kind="partial", handoff="Check the other survey fields."))
    assert result.status_code == 200
    menu = compare()
    assert menu["review"]["open_units"] == menu["handoff"]["open_units"] == menu["compare"]["open_units"] == 1
    with db.session_scope() as session:
        session.scalar(select(Contribution)).status = "hidden"
    monkeypatch.setattr(controls, "disabled_kinds", lambda: {"problem"})
    no_problems = compare()
    assert no_problems["star"]["paused"] and not no_problems["review"]["paused"]
    assert not no_problems["review"]["open_units"]
    monkeypatch.setattr(controls, "read_only", lambda: {"reason": "maintenance"})
    assert all(item["paused"] for item in compare().values())
