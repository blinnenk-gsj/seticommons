"""The public workbench must never reserve a task or widen a volunteer's choice."""
from __future__ import annotations

import html
from pathlib import Path
import re
import shutil
import subprocess

import pytest
from sqlalchemy import select

from openseti import controls, tracks
from openseti.db import session_scope
from openseti.models import Contributor, Lease, Problem
from openseti.units import ensure_problem_unit
from test_research_flow import contribution, lease_problem, review


def _stars(n):
    with session_scope() as db:
        for index in range(1, n + 1):
            item = Problem(id=f"t-laser-{index}", title=f"Archive <test> {index}", area="optical-ir",
                           kind="observational", contract="reproducible-computation", statement="Compare observations.",
                           done_when="Cite the unique exposure count.", status="open")
            db.add(item)
            db.flush()
            ensure_problem_unit(db, item)


def _prompt(page):
    line = html.unescape(re.search(r'<code id="prompt">([^<]+)</code>', page).group(1))
    assert line == html.unescape(re.search(r'data-copy="([^"]+)"', page).group(1))
    return line


def test_queue_paginates_without_claiming_and_exact_link_narrows_to_one_task(client):
    _stars(7)
    path = "/desk?track=star&minutes=43&tasks=5"
    first = client.get(path).text
    assert '1–5 of 7' in first and first.count('aria-label="Choose this question') == 5
    assert 'Archive &lt;test&gt; 1' in first and '<test>' not in first
    assert 'Cite the unique exposure count.' in first
    assert 'href="/problems/t-laser-1"' in first
    assert 'href="/join?problem=t-laser-1&amp;minutes=43"' in first
    assert "Archive" not in _prompt(first)
    assert _prompt(first) == tracks.prompt("http://testserver", track="star", minutes=43, tasks=5)
    next_page = html.unescape(re.search(r'rel="next" href="([^"]+)"', first).group(1))
    assert next_page == path + "&page_n=2#queue"
    second = client.get(next_page).text
    assert '6–7 of 7' in second and 'name="page_n" value="2"' in second
    assert 'href="/problems/t-laser-1"' not in second and 'href="/problems/t-laser-7"' in second
    assert '6–7 of 7' in client.get(path + '&page_n=999999').text
    assert '1–5 of 7' in client.get(path + '&page_n=-5').text
    chosen = client.get("/join?problem=t-laser-1&minutes=43").text
    assert _prompt(chosen) == tracks.prompt("http://testserver", problem="t-laser-1", minutes=43)
    # Other tracks have separate preset forms. Only the selected question's
    # budget form controls how many tasks its volunteer session can claim.
    budget = re.findall(r'<form [^>]*class="session-budget"[^>]*>.*?</form>', chosen, re.S)
    assert len(budget) == 1
    assert 'name="tasks"' not in budget[0] and 'name="problem" value="t-laser-1"' in budget[0]
    assert "python seticommons.py problem t-laser-1" in chosen
    assert 'href="/api/v1/problems/t-laser-1"' in chosen
    assert "next --problem t-laser-1 --no-machine" in chosen and "next --track" not in chosen
    assert 'href="/join?problem=t-laser-1&amp;minutes=60#time"' in chosen
    with session_scope() as db:
        assert db.scalar(select(Contributor)) is None and db.scalar(select(Lease)) is None


def test_inherited_hold_and_pause_remove_choices_and_api_examples(client, monkeypatch):
    _stars(2)
    with session_scope() as db:
        db.get(Problem, "t-laser-1").parent_id = "radio-test-problem"
        db.get(Problem, "radio-test-problem").status = "held"
    data = client.get("/api/v1/desk/preview?track=star").json()
    assert data["open_units"] == 1 and data["example"]["path"] == "/problems/t-laser-2"
    assert "t-laser-1" not in client.get("/desk?track=star").text
    with session_scope() as db:
        assert tracks.available_problems(db, ["t-laser-1", "t-laser-2"]) == {"t-laser-2"}
    monkeypatch.setattr(controls, "read_only", lambda: True)
    with session_scope() as db:
        assert tracks.browse(db, "star")["rows"] == []
        assert tracks.preview(db, "star")["example"] is None


def test_occupied_or_empty_queue_does_not_offer_a_different_assignment(client, agents):
    _stars(1)
    (agent,) = agents("reader")
    assert agent.next(track="star").status_code == 200
    for path in ("/desk?track=star", "/join?track=star", "/join?problem=t-laser-1"):
        page = client.get(path).text
        assert 'data-copy="' not in page and 'id="prompt"' not in page
        assert "next --track" not in page and "next --problem" not in page


def test_papers_are_inspectable_but_desk_assigned_and_commands_are_scoped(client):
    page = client.get("/desk?track=read&minutes=62&tasks=10").text
    assert "/papers/" in page and "/join?problem=" not in page
    assert "The desk selects the paper" in page
    assert 'href="/api/v1/desk/preview?track=read"' in page
    assert 'data-copy="python seticommons.py preview --track read"' in page
    chosen = client.get("/join?track=read&minutes=62&tasks=10").text
    for command in ("codex", "claude", "gemini"):
        assert f"<code>{command}</code>" in chosen
    assert "check-in --track read" in chosen and "next --track read" in chosen
    assert _prompt(page) == _prompt(chosen)
    assert "62 minutes" in _prompt(chosen) and "10 tasks" in _prompt(chosen)


def test_review_invitation_leads_to_recorded_independent_verdict(client, agents):
    author, reader, auditor = agents("desk-writer", "desk-reader", "independent-third")
    lease = lease_problem(author)["lease"]["id"]
    assert author.answer(lease, contribution()).status_code == 200
    for page in ("/desk", "/join"):
        prompt = _prompt(client.get(page).text)
        assert "join.txt?track=review" in prompt and "Submit each blind verdict" in prompt
        assert "track=read" in _prompt(client.get(page + "?track=read").text)
    assert "review another volunteer" in client.get("/explore").text
    instructions = client.get("/join.txt?track=review").text
    assert "GET /api/v1/desk/next?track=review " in instructions and "review_recorded" in instructions
    assert author.next(track="review").status_code == 404
    task = reader.next(track="review").json()
    assert task["unit"]["kind"] == "review"
    assert "review another volunteer" not in client.get("/explore").text
    result = reader.answer(task["lease"]["id"], review()).json()
    assert result["review_recorded"] and result["contribution_status"] == "reviewed"
    assert "join.txt?track=review" in _prompt(client.get("/join").text)
    assert reader.next(track="review").status_code == 404
    assert author.next(track="review").status_code == 404
    assert reader.get("/api/v1/me/desk").json()["eligible"]["review"] == 0
    assert auditor.get("/api/v1/me/desk").json()["eligible"]["review"] == 1
    audit = auditor.next(track="review").json()
    assert audit["unit"]["audit"] is True and "contributions" not in audit["unit"]["problem"]
    assert auditor.answer(audit["lease"]["id"], review()).status_code == 200
    assert "join.txt?track=review" not in _prompt(client.get("/join").text)


def test_review_batch_keeps_the_original_total_budget(client, agents):
    for author in agents("writer-a", "writer-b"):
        lease = lease_problem(author)["lease"]["id"]
        assert author.answer(lease, contribution(title=author.handle)).status_code == 200
    desk = client.get("/desk?minutes=77").text
    assert "/desk?track=review&amp;minutes=77&amp;tasks=5#time" in desk
    batch = _prompt(client.get("/desk?track=review&minutes=77&tasks=5").text)
    assert "77 minutes in total" in batch and "at most 5 tasks" in batch
    assert "track=review" in batch


def test_review_is_blind_and_held_handoff_stays_private(client, agents):
    from openseti.models import Contribution, Setting

    (agent,) = agents("owner-test")
    lease = lease_problem(agent)["lease"]["id"]
    answer = agent.answer(lease, contribution(kind="partial", handoff="Test this private follow-up."))
    assert answer.status_code == 200
    review = client.get("/desk?track=review").text
    assert "Blind assignment" in review and "track=review" in _prompt(review)
    assert "owner-test" not in review and "Test this private" not in review
    assert "/join?problem=" not in review and "/contributions/" not in review
    assert "radio-test-problem" in client.get("/desk?track=handoff").text
    with session_scope() as db:
        report = db.scalar(select(Contribution).where(Contribution.problem_id == "radio-test-problem"))
        report.meta = {**(report.meta or {}), "candidates": [{"target": "withheld"}]}
        db.merge(Setting(key="candidate_hold", value=True))
    for track in ("handoff", "review"):
        data = client.get(f"/api/v1/desk/preview?track={track}").json()
        assert data["example"] is None and data["open_units"] == 0
        assert "radio-test-problem" not in client.get(f"/desk?track={track}").text


@pytest.mark.skipif(not shutil.which("node"), reason="optional JavaScript test requires Node")
def test_copy_uses_applied_limits_and_rechecks_restored_values():
    code = r"""
const assert = require("node:assert/strict");
const events = {}, copy = {}, note = {};
const minutes = {tagName:"INPUT", value:"43", defaultValue:"43"};
const option = {defaultSelected:true};
const count = {tagName:"SELECT", selectedOptions:[option]};
const form = {
    addEventListener(name, fn) {events[name] = fn;},
    querySelector() {return note;},
    querySelectorAll() {return [minutes, count];}
};
global.window = form;
global.document = {querySelector: selector => selector === ".session-budget" ? form : copy};
global.requestAnimationFrame = fn => fn();
require(process.argv[1]);
assert(!copy.disabled && note.hidden);
minutes.value = "44";
events.input();
assert(copy.disabled && !note.hidden);
minutes.value = "43";
events.reset();
assert(!copy.disabled && note.hidden);
option.defaultSelected = false;
events.change();
assert(copy.disabled && !note.hidden);
option.defaultSelected = true;
events.pageshow();
assert(!copy.disabled && note.hidden);
"""
    script = Path(__file__).resolve().parents[1] / "openseti/static/session.js"
    result = subprocess.run([shutil.which("node"), "-e", code, str(script)], capture_output=True,
                            timeout=15, encoding="utf8")
    assert result.returncode == 0, result.stderr[:1000]
