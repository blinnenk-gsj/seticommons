"""A selection a volunteer sees must agree with the instructions the agent receives."""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select

from openseti import browse, tracks
from openseti.db import session_scope
from openseti.models import Contributor, Lease, Paper, PaperRelation, Problem


def _prompt(page):
    match = re.search(r'<code id="prompt">([^<]+)</code>', page.text)
    assert match, page.text[:250]
    line = html.unescape(match.group(1))
    assert line in [html.unescape(v) for v in re.findall(r'data-copy="([^"]+)"', page.text)]
    return line


def test_long_session_preserves_time_scope_and_count_through_setup(client):
    desk = client.get("/desk?track=read&minutes=1440&tasks=10")
    setup = tracks.setup_url(track="read", minutes=1440, tasks=10)
    assert 'action="/join" method="get"' in desk.text
    assert 'name="track" value="read"' in desk.text
    assert 'name="minutes" value="1440"' in desk.text and 'name="tasks" value="10"' in desk.text
    page = client.get(setup)
    line = _prompt(page)
    assert line == _prompt(desk)
    assert "24 hours in total" in line and "10 tasks" in line
    assert "/desk/next" not in line and "third-party" not in line
    protocol = client.get(line.split()[1])
    assert "Write and run your own analysis" in protocol.text
    assert "GET /api/v1/desk/next?track=read " in protocol.text
    assert "track=star" not in protocol.text
    assert "no-store" in protocol.headers["Cache-Control"]
    with session_scope() as db:
        assert db.scalar(select(Contributor)) is None
        assert db.scalar(select(Lease)) is None


def test_single_question_is_kept_out_of_a_queue_and_closes_safely(client):
    page = client.get("/join?problem=radio-test-problem&minutes=240")
    line = _prompt(page)
    assert "one task" in line and "4 hours" in line
    assert "Up to 10" not in page.text
    uri = line.split()[1]
    assert urlsplit(uri).query == "problem=radio-test-problem"
    assert "GET /api/v1/desk/next?problem=radio-test-problem " in client.get(uri).text
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").status = "closed"
    closed = client.get("/join?problem=radio-test-problem")
    assert "This work is unavailable" in closed.text and 'data-copy="' not in closed.text
    assert client.get(uri).status_code == 404
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").status = "held"
    assert client.get("/join?problem=radio-test-problem").status_code == 404
    assert client.get(uri).status_code == 404


@pytest.mark.parametrize("path", [
    "/join?track=read&problem=radio-test-problem", "/join?track=missing",
    "/join?problem=radio-test-problem&tasks=10", "/join?track=read&tasks=13",
    "/desk?minutes=1441", "/join?minutes=0", "/join.txt?track=read&track=star",
    "/join.txt?problem=missing", "/join.txt?campaign=missing",
    "/join.txt?kind=review", "/join.txt?track=bad%0Akey", "/join.txt?channel=missing",
])
def test_bad_selection_never_expands_into_a_general_round(client, path):
    r = client.get(path)
    assert r.status_code in (400, 404)
    assert "GET /api/v1/desk/next" not in r.text


def test_bad_input_is_not_echoed(client):
    r = client.get("/desk?minutes=private-test-material")
    assert r.status_code == 400 and "private-test-material" not in r.text


def test_pasted_references_and_all_terms_work_for_people_and_agents(client):
    for q in ("doi:10.1000/alpha", "https://doi.org/10.1000%2Falpha?abc=x",
              "https://arxiv.org/pdf/1701.00001v2.pdf#page=4", "beta 2017 NARROWBAND"):
        api = client.get("/api/v1/papers", params={"q": q}).json()
        assert [p["id"] for p in api["items"]] == ["alpha2017search"]
        web = client.get("/papers", params={"q": q, "page_n": 99999}).text
        assert 'href="/papers/alpha2017search"' in web
        assert 'href="/papers/gamma2020followup"' not in web
    assert browse.normalise("arXiv:astro-ph/9901001v2") == "astro-ph/9901001"
    for path in ("/api/v1/papers", "/api/v1/problems"):
        assert client.get(path, params={"q": "zx_%"}).json()["total"] == 0
    r = client.get("/api/v1/problems", params={"q": "volume alpha2017search"}).json()
    assert [p["id"] for p in r["items"]] == ["radio-test-problem"]
    assert client.get("/api/v1/problems?stage=unrecognised").status_code == 400


def test_background_is_identifiable_and_citation_degree_counts_only_citations(client):
    with session_scope() as db:
        db.get(Paper, "gamma2020followup").context = True
        db.get(Paper, "delta1961equation").kind = "commentary"
        assert not browse.citation_counts(db, ["gamma2020followup"])  # complements
        db.add(PaperRelation(source_id="alpha2017search", target_id="gamma2020followup", type="cites"))
        db.add(PaperRelation(source_id="delta1961equation", target_id="gamma2020followup",
                             type="cites", status="proposed"))
        db.flush()
        assert browse.citation_counts(db, ["gamma2020followup"]) == {"gamma2020followup": 1}
    library = client.get("/papers").text
    assert 'href="/papers/alpha2017search"' in library
    assert 'href="/papers/gamma2020followup"' not in library
    assert 'href="/papers/delta1961equation"' not in library
    assert 'href="/papers/gamma2020followup"' in client.get("/papers?q=doi:10.1000/gamma").text
    assert 'href="/papers/delta1961equation"' in client.get("/papers?kind=commentary").text
    assert 'href="/papers/gamma2020followup"' in client.get("/papers?context=1&sort=citations").text
