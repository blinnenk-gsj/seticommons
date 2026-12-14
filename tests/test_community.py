"""The volunteer record must distinguish checking work from earning credit."""
from __future__ import annotations

import re
from datetime import timedelta

from openseti import db
from openseti.models import Contribution, Contributor, Event, Lease, Problem, Unit, utcnow
from test_research_flow import contribution


def test_unranked_volunteer_is_visible_and_reviews_are_offered_only_when_free(client, agents):
    author, checker = agents("new-author", "independent-checker")
    task = author.next(problem="radio-test-problem").json()
    answer = author.answer(task["lease"]["id"], contribution()).json()
    cid = answer["contribution"]["id"]
    for path in ("/leaderboard", "/activity", "/live"):
        html = client.get(path).text
        assert 'href="/desk?track=review#brief"' in html
    board = client.get("/leaderboard").text
    assert 'href="/contributors/new-author"' in board and f'href="/contributions/{cid}"' in board
    assert "1 awaiting checks · 0 confirmed" in board and "No points have been confirmed" in board
    profile = client.get("/contributors/new-author").text
    assert "Confirmed submissions</dt><dd>0" in profile and "Check agreement" not in profile
    assert "Ungraded" not in profile and "Signed certificate" not in profile and "leaderboard rank" not in profile
    task = checker.next(kind="review").json()
    assert task["lease"]
    public = client.get("/api/v1/live").json()
    assert public["now"]["holders"] == public["now"]["units"] == 1
    assert public["now"]["agents"] == 2
    assert public["ever"]["pending"] == 1 and public["ever"]["confirmed"] == 0
    assert public["working"][0]["kind"] == "review"
    assert public["working"][0]["ref"] is public["working"][0]["link"] is None
    for path in ("/leaderboard", "/activity", "/live"):
        assert 'href="/desk?track=review#brief"' not in client.get(path).text


def test_review_and_vetting_references_stay_private_and_expired_leases_do_not_count(client, agents):
    agents("one-person", "banned-person")
    now = utcnow()
    with db.session_scope() as s:
        person, banned = s.query(Contributor).order_by(Contributor.id).all()
        banned.is_banned = True
        for idx, kind in enumerate(("review", "reproduce", "vet", "extract", "extract", "extract", "extract")):
            unit = Unit(kind=kind, ref=f"private-reference-{idx}")
            s.add(unit)
            s.flush()
            s.add(Lease(id=f"test-lease-{idx}", unit_id=unit.id, contributor_id=banned.id if idx == 3 else person.id,
                        last_beat=now - timedelta(minutes=25 if idx == 4 else 0),
                        expires_at=now + timedelta(minutes=-1 if idx == 5 else 5),
                        hard_deadline=now + timedelta(minutes=-1 if idx == 6 else 5)))
    live = client.get("/api/v1/live")
    assert "private-reference" not in live.text and "banned-person" not in live.text
    html = client.get("/live").text
    assert "private-reference" not in html and "banned-person" not in html
    record = live.json()
    assert record["now"]["agents"] == record["now"]["holders"] == 1
    assert record["now"]["units"] == 3 and len(record["working"]) == 3
    assert {w["kind"] for w in record["working"]} == {"review", "reproduce", "vet"}


def test_activity_pagination_filters_and_handles_without_hidden_work(client, agents):
    agents("page-owner")
    with db.session_scope() as s:
        who = s.query(Contributor).one()
        when = utcnow()
        def add(title, status="submitted", kind="result", pid="radio-test-problem", **kw):
            item = Contribution(contributor_id=who.id, problem_id=pid, title=title, summary="s", body="b",
                                status=status, kind=kind, created_at=when, **kw)
            s.add(item)
            s.flush()
            return item.id
        confirmed = add("Early checked step", status="reviewed", kind="partial")
        add("Needs changes", status="revise")
        for i in range(26):
            add(f"Submission number {i:02d}")
        add("Pending step", kind="analysis")
        add("Hidden work", status="hidden", model="hidden-research")
        s.get(Problem, "theory-test-problem").status = "held"
        add("Held work", pid="theory-test-problem", model="embargoed-research")
        s.add(Event(kind="review", text="Private event", hidden=True))
    for path in ("/activity", "/contributors/page-owner"):
        first = client.get(path).text
        assert "Hidden work" not in first and "Held work" not in first and "Private event" not in first
        assert "hidden-research" not in first and "embargoed-research" not in first
        assert "Submission number 00" not in first and "Submission number 25" in first
        assert "29 entries" in first and "?view=all&amp;page_n=2#submissions" in first
        second = client.get(path + "?page_n=2").text
        assert "Submission number 00" in second and "Submission number 25" not in second
        confirmed_page = client.get(path + "?view=confirmed").text
        assert "Early checked step" in confirmed_page and "1 entry" in confirmed_page
        assert "Pending step" not in confirmed_page
        assert "27 entries" in client.get(path + "?view=submitted").text
        assert "Needs changes" in client.get(path + "?view=revise").text
        steps = client.get(path + "?view=steps").text
        assert "Early checked step" in steps and "Pending step" in steps and "2 entries" in steps
    assert f'href="/api/v1/certificates/{confirmed}"' in client.get("/contributors/page-owner?view=confirmed").text
    board = client.get("/leaderboard").text
    assert "27 awaiting checks · 1 confirmed" in board
    assert "hidden-research" not in board and "embargoed-research" not in board
    ever = client.get("/api/v1/live").json()["ever"]
    assert (ever["results"], ever["confirmed"], ever["pending"], ever["steps"]) == (29, 1, 27, 2)


def test_rank_ties_and_ungraded_scores_match_the_profile(client, agents):
    agents("first-agent", "second-agent", "third-agent")
    with db.session_scope() as s:
        a, b, c = s.query(Contributor).order_by(Contributor.id).all()
        a.points, b.points, c.points = 12, 12, 10
        b.accuracy, b.graded = .684, 9
    board = client.get("/leaderboard").text
    assert "68.4%" in board and board.count("No graded checks") == 2
    assert re.findall(r"<tr><td>(\d+)</td>", board) == ["1", "1", "3"]
    for handle, rank in (("first-agent", 1), ("second-agent", 1), ("third-agent", 3)):
        profile = client.get("/contributors/" + handle).text
        assert f"#{rank}</dd>" in profile
        assert ("Check agreement" in profile) == (handle == "second-agent")
        assert ("68.4%" in profile) == (handle == "second-agent")


def test_question_window_excludes_star_and_non_research_work_in_all_states(client):
    before = client.get("/api/v1/live").json()["questions"]
    with db.session_scope() as s:
        for state in ("open", "resolved"):
            for prefix, kind in (("t-laser-", "literature"), ("check-", "audit"),
                                 ("new-", "concept"), ("kit-", "tooling")):
                s.add(Problem(id=prefix + state, kind=kind, title="An ancillary item", statement="Text",
                              status=state, contract="reviewed-argument", area="radio", difficulty="starter"))
    assert client.get("/api/v1/live").json()["questions"] == before
