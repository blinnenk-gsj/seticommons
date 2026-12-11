"""The public board follows actual research work, without exposing the desk's private assignments."""
from __future__ import annotations

from datetime import timedelta
from html import unescape

from sqlalchemy import func, select

from conftest import ADMIN
from openseti import board, db, tracks
from openseti.models import Contribution, Contributor, Lease, Problem, utcnow
from test_research_flow import contribution, lease_problem, review

RADIO = "radio-test-problem"
THEORY = "theory-test-problem"
API = "/api/v1/board"


def _data(client, **params):
    response = client.get(API, params=params)
    assert response.status_code == 200, response.text
    data = response.json()
    counts = data["counts"]
    assert sum(counts[key] for key in ("open", "active", "review", "confirmed")) == counts["all"]
    assert data["total"] == counts[data["filters"]["state"]]
    return data


def _radio(client):
    data = _data(client, channel="radio")
    assert data["total"] == 1
    return data["items"][0]


def test_board_assignment_review_and_acceptance_are_distinct(client, agents):
    author, reviewer = agents("board-researcher", "board-referee")
    item = _radio(client)
    assert item["state"] == "open" and item["active_leases"] == 0
    prompt = tracks.prompt("http://testserver", problem=RADIO)
    assert item["assignment"] == {"url": tracks.setup_url(problem=RADIO), "prompt": prompt}
    html = unescape(client.get("/board?channel=radio").text)
    assert f'data-copy="{prompt}"' in html and f'href="/problems/{RADIO}"' in html
    assert client.get(item["assignment"]["url"]).status_code == 200
    with db.session_scope() as s:
        assert s.scalar(select(func.count(Lease.id))) == 0

    lease = lease_problem(author)["lease"]["id"]
    item = _radio(client)
    assert item["state"] == "active" and item["active_leases"] == 1 and item["assignment"] is None
    assert _data(client, state="open", channel="radio")["total"] == 0
    assert lease not in client.get(API).text and author.handle not in client.get("/board").text

    result = author.answer(lease, contribution()).json()["contribution"]
    item = _radio(client)
    assert item["state"] == "review" and item["result"] is None and item["assignment"] is None
    assert item["submission"]["id"] == result["id"] and item["submission"]["scope"] == "result"
    assert author.next(track="review").status_code == 404
    ref = reviewer.next(track="review").json()["lease"]["id"]
    html = unescape(client.get("/board?state=review").text)
    assert tracks.setup_url(track="review") in html and f'/contributions/{result["id"]}' in html
    assert "data-copy=" not in html
    for text in (html, client.get(API).text):
        assert reviewer.handle not in text and ref not in text
    assert _radio(client)["state"] == "review"
    assert reviewer.answer(ref, review()).status_code == 200
    item = _radio(client)
    assert item["state"] == "confirmed" and item["question_status"] == "open"
    assert item["result"]["status"] == "reviewed" and item["assignment"] is None
    assert "Reviewed result" in client.get("/board?state=confirmed").text
    url = f'/api/v1/admin/contributions/{result["id"]}/accept'
    assert client.post(url, headers=ADMIN, json={"resolve_problem": True}).status_code == 200
    item = _radio(client)
    assert item["state"] == "confirmed" and item["result"]["status"] == "accepted"
    assert item["question_status"] == "resolved" and item["assignment"] is None


def test_progress_overlapping_assignments_and_expiry(client, agents):
    first, second, referee = agents("board-first", "board-next", "board-check")
    lease = lease_problem(first)["lease"]["id"]
    step = {"kind": "partial", "title": "Pilot on the first cadence",
            "summary": "The first cadence gives a drift grid for checking the remaining data.",
            "body": "Method and pilot numbers. " * 20,
            "handoff": "Done: one cadence. Next: test the other eleven and inject simulated signals."}
    assert first.answer(lease, step).status_code == 200
    item = _radio(client)
    assert item["state"] == "review" and item["submission"]["scope"] == "step"
    assert "Submitted step" in client.get("/board").text
    second_lease = lease_problem(second)["lease"]["id"]
    data = _data(client, channel="radio", state="active")
    assert data["counts"]["review"] == 0 and data["items"][0]["submission"]["scope"] == "step"
    with db.session_scope() as s:
        s.get(Lease, second_lease).hard_deadline = utcnow() - timedelta(seconds=1)
    assert _radio(client)["state"] == "review"
    check = referee.next(track="review").json()["lease"]["id"]
    assert referee.answer(check, review()).status_code == 200
    item = _radio(client)
    assert item["state"] == "open" and item["step"]["status"] == "reviewed"
    assert item["result"] is None and item["assignment"]
    assert _data(client, state="confirmed")["total"] == 0
    assert "Reviewed step" in client.get("/board").text


def test_moderated_work_excluded_before_counts_and_pagination(client, agents):
    (owner,) = agents("board-owner")
    with db.session_scope() as s:
        who = s.scalar(select(Contributor.id).where(Contributor.handle == owner.handle))
        s.get(Problem, THEORY).status = "held"
        s.get(Problem, "audit-alpha2017search").status = "hidden"
        for pid, parent in (("private-child", THEORY), ("public-child", RADIO), ("t-laser-test", None)):
            s.add(Problem(id=pid, title=pid, area="radio", statement="Observation", parent_id=parent,
                          kind="methods", contract="reviewed-argument"))
        s.flush()
        for pid, status in [(RADIO, "hidden"), (RADIO, "withdrawn"), (RADIO, "held"),
                            (THEORY, "submitted"), ("private-child", "reviewed")]:
            s.add(Contribution(problem_id=pid, title="Unpublished", kind="negative", status=status,
                               summary="Summary", body="Body", contributor_id=who))
        s.flush()
        hidden = s.scalar(select(Contribution.id).where(Contribution.status == "hidden"))
        s.add(Contribution(problem_id=RADIO, title="Dependent report", kind="result", status="submitted",
                           summary="Summary", body="Body", contributor_id=who, uses=[hidden]))
    data = _data(client, channel="radio")
    assert data["counts"] == {"all": 2, "open": 2, "review": 0, "active": 0, "confirmed": 0}
    assert {r["id"] for r in data["items"]} == {RADIO, "public-child"}
    assert _data(client)["total"] == 2
    assert _data(client, q="public-child", channel="radio")["total"] == 1
    for path in (API, "/board"):
        text = client.get(path).text
        assert THEORY not in text and "private-child" not in text and "/contributions/" not in text
    assert not _data(client, q="private-child")["items"]


def test_candidate_hold_keeps_assignment_and_author_reads_separate(client, agents):
    from test_verification import FLAG

    (owner,) = agents("private-candidate")
    assert client.post("/api/v1/admin/candidate-hold", headers=ADMIN, json={"on": True}).status_code == 200
    lease = lease_problem(owner)["lease"]["id"]
    result = owner.answer(lease, contribution(candidates=[{**FLAG, "id": "withhold-this"}]))
    cid = result.json()["contribution"]["id"]
    assert owner.get(f"/api/v1/contributions/{cid}").status_code == 200
    assert client.get(f"/api/v1/contributions/{cid}").status_code == 404
    for headers in ({}, owner.h):
        data = client.get(API, headers=headers, params={"channel": "radio"}).json()
        assert data["counts"]["review"] == 0 and data["items"][0]["submission"] is None
        text = client.get("/board", headers=headers).text
        assert f"/contributions/{cid}" not in text and "withhold-this" not in text


def test_filters_empty_states_pagination_and_desk_pause(client, monkeypatch):
    all_items = _data(client)
    assert all_items["total"] == 3 and any(i["kind"] == "audit" for i in all_items["items"])
    assert _data(client, channel="radio", q="alpha2017search")["total"] == 1
    assert _data(client, area="theory", q="null   posterior")["items"][0]["id"] == THEORY
    assert not _data(client, q="%")["items"]
    assert "No confirmed results yet" in client.get("/board?state=confirmed").text
    escaped = client.get("/board", params={"q": '"><script>alert(1)</script>'}).text
    assert "No work matches these filters" in escaped and "<script>alert(1)" not in escaped
    for query in ("channel=unknown", "area=unknown", "state=hidden", "page_n=0"):
        assert 400 <= client.get(f"{API}?{query}").status_code < 500
    monkeypatch.setattr(board, "PAGE_SIZE", 1)
    filters = {"state": "open", "area": "radio", "q": "alpha2017search"}
    first, second = _data(client, **filters), _data(client, page_n=2, **filters)
    assert first["pages"] == 2 and first["items"][0]["id"] != second["items"][0]["id"]
    html = unescape(client.get("/board", params=filters).text)
    assert 'rel="next" href="/board?state=open&area=radio&q=alpha2017search&page_n=2"' in html
    assert _data(client, page_n=999, **filters)["page_n"] == 2
    assert client.post("/api/v1/admin/accepting", headers=ADMIN, json={"accepting": False}).status_code == 200
    assert _radio(client)["assignment"] is None
    html = client.get("/board?channel=radio").text
    assert "Unavailable" in html and "data-copy=" not in html
