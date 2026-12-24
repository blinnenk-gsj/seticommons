"""The homepage connects public assignment links to the matching research step."""
from html import unescape
import re

import pytest
from sqlalchemy import func, select

from openseti import db, studies
from openseti.models import Contribution, Contributor, Lease, Problem
from test_research_flow import contribution, lease_problem, review


PID = "radio-test-problem"


@pytest.fixture
def study(client, monkeypatch):
    monkeypatch.setattr(studies, "catalogue", lambda: [
        {"channel": "radio", "name": "Test radio survey", "headline": "Which spectrum?",
         "summary": "Observation.", "open": "Repeat the test.", "reading": [],
         "steps": [{"stage": "evidence", "id": PID}, {"stage": "measure", "id": "theory-test-problem"}]}])
    return client


def receipt(page, pid=PID):
    return re.search(fr'<div class="step-report" data-refresh="receipt-{pid}">(.*?)</div>', page, re.S)[1]


def test_task_links_and_reviews_follow_the_public_report_without_assigning_reviewers(study, agents):
    owner, reviewer = agents("radio-author", "independent-reader")
    initial = study.get("/explore?private=test-not-a-link").text
    assert 'data-copy-link="http://testserver/explore#radio-test-problem"' in initial
    assert "test-not-a-link" not in initial
    assert "first to submit" in receipt(initial)
    assert "data-copy-link=" not in study.get("/live").text
    with db.session_scope() as s:
        assert s.scalar(select(func.count(Lease.id))) == 0

    item = owner.answer(lease_problem(owner)["lease"]["id"], contribution()).json()["contribution"]
    link = f'/contributions/{item["id"]}'
    for path in ("/explore", "/fragments/activity"):
        html = unescape(study.get(path).text)
        row = receipt(html)
        assert link in row and "Awaiting review" in row and "@radio-author" in row
        assert "first to submit" in receipt(html, "theory-test-problem")
        assert "independent-reader" not in html
    live = study.get("/live").text
    assert 'data-copy-link="http://testserver/desk?track=review#brief"' in live
    assigned = reviewer.next(track="review").json()["lease"]["id"]
    for path in ("/", "/explore", "/fragments/activity"):
        html = study.get(path).text
        assert assigned not in html and "independent-reader" not in html
    assert reviewer.answer(assigned, review()).status_code == 200
    assert "Reviewed" in receipt(study.get("/fragments/activity").text)
    assert '/desk?track=review#brief' in study.get("/live").text  # spot audit available


def test_latest_receipt_respects_holds_and_shows_history_after_withdrawal(study):
    with db.session_scope() as s:
        author = Contributor(handle="reader", key_hash="z" * 64)
        s.add(author)
        s.flush()
        a, b = [Contribution(problem_id=PID, contributor_id=author.id, status=status, kind="result",
                             title="Metadata", summary="Test", body="Test") for status in ("reviewed", "submitted")]
        s.add_all([a, b])
        s.flush()
        first, latest = a.id, b.id
    row = receipt(study.get("/explore").text)
    assert f"/contributions/{latest}" in row and "All 2" in row
    with db.session_scope() as s:
        s.get(Contribution, latest).status = "held"
    row = receipt(study.get("/fragments/activity").text)
    assert f"/contributions/{first}" in row and f"/contributions/{latest}" not in row and "All 2" not in row
    with db.session_scope() as s:
        s.get(Contribution, first).status = "withdrawn"
    row = receipt(study.get("/explore").text)
    assert "research history" in row and "first to submit" not in row
    with db.session_scope() as s:
        s.get(Problem, PID).status = "held"
    for path in ("/", "/explore", "/fragments/activity"):
        assert f'data-refresh="receipt-{PID}"' not in study.get(path).text
