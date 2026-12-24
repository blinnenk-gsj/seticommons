"""The homepage, the findings page and the star map show only work that still stands."""
import pytest
from sqlalchemy import select

from openseti import db, findings
from openseti.models import Contribution, Contributor, Problem, Review, Unit
from test_targets import sclient  # noqa: F401  three-star catalogue and five target tasks

PID = "radio-test-problem"


@pytest.fixture()
def told(client, monkeypatch):
    """One reviewed contribution with a plain-language retelling."""
    with db.session_scope() as s:
        author, reader = Contributor(handle="finder", key_hash="f" * 64, points=30), Contributor(handle="checker", key_hash="c" * 64)
        s.add_all([author, reader])
        s.flush()
        c = Contribution(problem_id=PID, contributor_id=author.id, status="reviewed", kind="result",
                         title="Technical <probe-title>", summary="Technical summary", body="Body")
        s.add(c)
        s.flush()
        s.add(Review(contribution_id=c.id, reviewer_id=reader.id, verdict="sound", comments="Checked"))
        cid = c.id
    monkeypatch.setattr(findings, "retold", lambda: [{"id": cid, "title": "A plain headline", "text": "Plain words.",
                                                      "figure": "gap"}])
    return client, cid


def test_a_finding_links_to_its_evidence_and_checker(told):
    client, cid = told
    for path in ("/", "/findings"):
        html = client.get(path).text
        assert "A plain headline" in html and f'href="/contributions/{cid}"' in html, path
        assert "/contributors/finder" in html and "/contributors/checker" in html, path
    result = client.get(f"/contributions/{cid}").text
    assert "In plain words" in result and "Technical summary" in result
    assert "<probe-title>" not in result + client.get("/findings").text


@pytest.mark.parametrize("status", ["submitted", "revise", "contested", "rejected", "withdrawn", "hidden", "held", "not-reproduced"])
def test_a_retelling_disappears_when_its_result_no_longer_stands(told, status):
    client, cid = told
    with db.session_scope() as s:
        s.get(Contribution, cid).status = status
    for path in ("/", "/findings", f"/contributions/{cid}"):
        assert "A plain headline" not in client.get(path).text, path


@pytest.mark.parametrize("change", ["ban", "hold"])
def test_a_retelling_follows_bans_and_held_questions(told, change):
    client, cid = told
    with db.session_scope() as s:
        if change == "ban":
            s.scalar(select(Contributor).where(Contributor.handle == "finder")).is_banned = True
        else:
            s.get(Problem, PID).status = "held"
    for path in ("/", "/findings"):
        html = client.get(path).text
        assert "A plain headline" not in html and "Technical" not in html, path
    if change == "ban":
        assert "/contributors/finder" not in client.get("/").text


def test_an_open_blind_audit_hides_who_checked_the_work(told):
    client, cid = told
    with db.session_scope() as s:
        s.add(Unit(kind="review", ref=str(cid), status="open", payload={"audit": True}))
    for path in ("/", "/findings"):
        html = client.get(path).text
        assert "A plain headline" in html and "/contributors/checker" not in html, path


def test_findings_page_bounds(client):
    assert client.get("/findings").status_code == client.head("/findings").status_code == 200
    assert client.get("/findings?area=nope").status_code == 404
    assert client.get("/findings?page_n=999").status_code == 404
    assert client.get("/findings?page_n=0").status_code == 400


def test_star_map_places_each_star_at_its_distance(sclient):
    response = sclient.get("/sky.json")
    assert response.headers["cache-control"] == "public, max-age=300"
    stars = {row[0]: row for row in response.json()["stars"]}
    assert set(stars) == {"111", "222", "333"}
    for _, _, x, y, z, ly, *_ in stars.values():
        assert (x * x + y * y + z * z) ** .5 == pytest.approx(ly, abs=.03)
    assert all(row[8] == 0 for row in stars.values())


def test_globe_leaves_out_stars_beyond_its_edge(sclient, monkeypatch):
    from openseti import sky
    near = {row[0]: row[5] for row in sclient.get("/sky.json").json()["stars"]}
    monkeypatch.setattr(sky, "MAP_LY", (min(near.values()) + max(near.values())) / 2)
    kept = {row[0] for row in sclient.get("/sky.json").json()["stars"]}
    assert kept == {sid for sid, ly in near.items() if ly <= sky.MAP_LY} and 0 < len(kept) < len(near)
    html = sclient.get("/").text
    assert f"<dt>nearby stars mapped</dt><dd>{len(kept)}</dd>" in html and f"{len(kept)} waiting" in html


def test_homepage_leads_to_the_whole_record(sclient):
    """The library, map, questions and tools stay on the homepage itself, not only in the footer."""
    main = sclient.get("/").text.split("<main", 1)[1].split("</main>", 1)[0]
    for url in ("/papers", "/network", "/glossary", "/problems", "/channels/radio", "/stars", "/projects", "/surveys",
                "/grand-problems", "/coverage", "/dead-ends", "/workshop", "/board"):
        assert f'href="{url}"' in main, url
        assert sclient.get(url).status_code == 200, url
    assert 'action="/papers#list"' in main and "netpreview.js" in sclient.get("/").text


def test_every_public_menu_link_opens(client):
    import re
    html = client.get("/").text
    chrome = html[html.index("<header"):html.index("<main")] + html[html.index("<footer"):]
    paths = {p for p in re.findall(r'href="(/[^"#?]*)', chrome) if not p.startswith(("/static", "/auth"))}
    assert {"/explore", "/findings", "/leaderboard", "/about", "/desk"} <= paths
    for path in sorted(paths):
        assert client.get(path).status_code == 200, path
