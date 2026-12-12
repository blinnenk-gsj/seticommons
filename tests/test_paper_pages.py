"""The public library must stay current without loading whole related records."""
from sqlalchemy import event, select

from openseti import db
from openseti.models import Answer, Contributor, Idea, Paper, PaperRelation, Problem, Unit
from openseti.paper_pages import detail, open_references


def _question(pid, **kwargs):
    return Problem(id=pid, title=f"Question {pid}", kind="theory", area="radio", statement="Full statement",
                   contract="reviewed-argument", **kwargs)


def test_paper_links_and_ideas_follow_current_state_and_exact_json_ids(client):
    # LIKE wildcards and a shared ID prefix must never be mistaken for exact list membership.
    pid = "test_a"
    with db.session_scope() as s:
        s.add(Paper(id=pid, title="Primary study", status="verified"))
        s.add(Paper(id="neighbour", title="Original title", status="verified"))
        s.add(Paper(id="other", title="Private neighbour", status="held"))
        s.add(Idea(id="a", name="Correct origin", origin=[pid]))
        s.add(Idea(id="b", name="Later development", later=[pid]))
        s.add(Idea(id="c", name="Incorrect match", later=["testXa", pid + "-longer"]))
        s.add(_question("exact", references=[pid]))
        s.add(_question("partial", references=["testXa", pid + "-longer"]))
        s.add(_question("t-laser-123", references=[pid]))
        s.flush()
        s.add(PaperRelation(source_id=pid, target_id="neighbour", type="cites"))
        s.add(PaperRelation(source_id=pid, target_id="other", type="cites"))
        s.add(PaperRelation(source_id="neighbour", target_id=pid, type="extends", status="proposed"))

    page = client.get("/papers/" + pid)
    assert page.status_code == 200
    assert "Correct origin" in page.text and "Later development" in page.text
    assert "Incorrect match" not in page.text and "Private neighbour" not in page.text
    assert "Question exact" in page.text and "Question partial" not in page.text
    assert "Question t-laser-123" not in page.text
    assert "Original title" in page.text and "<b>extends</b>" not in page.text

    with db.session_scope() as s:
        s.get(Paper, "neighbour").title = "Changed title"
        s.get(Idea, "a").origin = []
        s.scalar(select(PaperRelation).where(PaperRelation.target_id == pid)).status = "accepted"
    changed = client.get("/papers/" + pid).text
    assert "Changed title" in changed and "<b>extends</b>" in changed
    assert "Correct origin" not in changed and "Original title" not in changed
    with db.session_scope() as s:
        s.get(Paper, "neighbour").status = "hidden"
    assert "Changed title" not in client.get("/papers/" + pid).text
    assert client.get("/papers/neighbour").status_code == 404
    assert client.get("/api/v1/papers/neighbour").status_code == 404
    data = client.get("/api/v1/papers/" + pid).json()
    assert not data["relations_out"] and not data["relations_in"]
    assert {q["id"] for q in data["problems"]} == {"exact", "t-laser-123"}
    assert client.get("/papers/not-a-paper").status_code == 404


def test_held_parent_removes_citing_question_and_library_badge(client):
    pid = "oldie1960interstellar"
    with db.session_scope() as s:
        s.add(_question("parent"))
        s.flush()
        s.add(_question("child", parent_id="parent", references=[pid, pid], target_paper_id=pid))
    with db.session_scope() as s:
        assert open_references(s)[pid] == 1
    assert "Question child" in client.get("/papers/" + pid).text
    with db.session_scope() as s:
        s.get(Problem, "parent").status = "held"
    assert "Question child" not in client.get("/papers/" + pid).text
    assert "Question child" not in client.get("/api/v1/papers/" + pid).text
    with db.session_scope() as s:
        assert pid not in open_references(s)
        s.get(Problem, "parent").status = "open"
    assert "Question child" in client.get("/papers/" + pid).text


def test_frontier_reader_attribution_requires_agreement_in_the_latest_round(client):
    pid = "oldie1960interstellar"
    with db.session_scope() as s:
        who = Contributor(handle="reader", github_login="reader-credit", key_hash="a" * 64)
        unit = Unit(kind="frontier", ref=pid)
        s.add_all([who, unit])
        s.flush()
        s.add(Answer(unit_id=unit.id, contributor_id=who.id, lease_id="test-receipt", agreed=False,
                     payload={"by": "spoofed", "agreed": True, "result": "Publication result",
                              "next_steps": [{"step": "Collect more evidence."}]}))
    url = "/papers/" + pid
    assert "Publication result" not in client.get(url).text
    with db.session_scope() as s:
        s.scalar(select(Answer).where(Answer.lease_id == "test-receipt")).agreed = True
    confirmed = client.get(url).text
    assert "Publication result" in confirmed and "reader-credit" in confirmed and "spoofed" not in confirmed
    with db.session_scope() as s:
        s.add(Unit(kind="frontier", ref=pid))
    assert "Publication result" not in client.get(url).text


def test_link_checks_respect_status_without_rendering_the_graph(client, monkeypatch):
    from openseti import paper_pages

    def unexpected(*args):
        raise AssertionError("HEAD should not assemble a catalogue or graph")

    monkeypatch.setattr(paper_pages, "detail", unexpected)
    monkeypatch.setattr(paper_pages, "open_references", unexpected)
    with db.session_scope() as s:
        s.add(Paper(id="preview", title="Preview", status="verified"))
        s.add(Paper(id="private", title="Private", status="held"))
    for path in ("/papers", "/papers/preview"):
        response = client.head(path)
        assert response.status_code == 200 and not response.content
        assert response.headers["content-type"].startswith("text/html")
        assert "content-length" not in response.headers
    assert client.head("/papers/private").status_code == 404
    assert client.head("/papers/not-found").status_code == 404


def test_paper_sql_is_bounded_by_sections_not_citation_count(client):
    pid = "unlinked-study"
    with db.session_scope() as s:
        s.add(Paper(id=pid, title="Test graph", status="verified"))
        for i in range(40):
            s.add(Paper(id=f"study-{i}", title=f"Study {i}", status="verified", authors=["A"] * 50))
        s.flush()
        for i in range(40):
            s.add(PaperRelation(source_id=f"study-{i}", target_id=pid, type="cites"))
    with db.session_scope() as s:
        calls = []
        connection = s.connection()

        def capture(conn, cursor, statement, parameters, context, many):
            calls.append(statement.lower())

        event.listen(connection, "before_cursor_execute", capture)
        try:
            record = detail(s, pid)
            assert len(record["in_rel"]) == len(record["titles"]) == 40
            assert record["titles"]["study-35"] == "Study 35"
            assert len(calls) <= 5
            assert not any("ideas.summary" in sql or "problems.statement" in sql for sql in calls)
            assert sum("papers.authors" in sql for sql in calls) == 1
        finally:
            event.remove(connection, "before_cursor_execute", capture)
