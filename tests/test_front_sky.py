"""Public sky layers and the small, read-only activity refresh used on the home page."""
from datetime import timedelta
from html.parser import HTMLParser

import pytest
from sqlalchemy import select

from conftest import Agent
from openseti import db, sky, targets
from openseti.models import Contribution, Contributor, Lease, Problem, utcnow
from test_targets import sclient  # noqa: F401  three-star catalogue and five target tasks


class Front(HTMLParser):
    def __init__(self, response):
        super().__init__()
        assert response.status_code == 200, response.text[:200]
        self.html = response.text
        self.tags = []
        self.feed(self.html)
        self.close()
        self.links = {a["href"] for tag, a in self.tags if tag == "a" and "href" in a}
        self.dots = {a["data-id"]: a for tag, a in self.tags if tag == "circle" and "data-id" in a}
        self.hooks = [a["data-refresh"] for _, a in self.tags if "data-refresh" in a]

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def _leases():
    with db.session_scope() as session:
        return session.execute(select(Lease.id, Lease.status, Lease.last_beat, Lease.expires_at)
                               .order_by(Lease.id)).all()


def _answer(client):
    owner = Agent(client, "star-observer")
    task = owner.next(problem="t-acc-111").json()
    answer = owner.answer(task["lease"]["id"], {
        "kind": "result", "title": "Acceleration estimate for Star One",
        "summary": "The measured acceleration is consistent with the companion model.",
        "body": "## Method\n\n" + "Subtract the companion term and propagate the astrometric uncertainties. " * 6,
        "code_url": "https://github.com/example/analysis", "commit": "abc1234",
        "outputs": [{"name": "a_limit", "value": 2e-9, "tolerance": 1e-10},
                    {"name": "verdict", "value": "explained"}],
    })
    assert answer.status_code == 200, answer.text
    return answer.json()["contribution"]["id"]


def test_hammer_seam_poles_orientation_and_boundary():
    assert sky.hammer(180, 0) == (340, 174)
    assert sky.hammer(0, 0) == (652, 174)
    assert sky.hammer(360, 0) == (28, 174)
    for ra in range(0, 361, 15):
        assert sky.hammer(ra, 90) == (340, 18)
        assert sky.hammer(ra, -90) == (340, 330)
        for dec in range(-90, 91, 15):
            x, y = sky.hammer(ra, dec)
            x2, y2 = sky.hammer(360 - ra, -dec)
            assert (x + x2, y + y2) == pytest.approx((680, 348), abs=.01)
            assert ((x - 340) / 312) ** 2 + ((y - 174) / 156) ** 2 <= 1.0001
    assert sky.hammer(90, 30)[0] > 340 > sky.hammer(270, 30)[0]
    assert sky.hammer(180, 30)[1] < 174 < sky.hammer(180, -30)[1]
    # An interior meridian must pass through a catalogue position on the same grid.
    x, y = sky.hammer(120, 45)
    assert f"{x:g},{y:g}" in sky.graticule()


def test_projected_catalogue_and_gets_leave_the_desk_untouched(sclient):
    assert not _leases()
    page = Front(sclient.get("/explore"))
    assert sum("data-sky" in attrs for _, attrs in page.tags) == 1
    buttons = {a.get("aria-label") for tag, a in page.tags if tag == "button"}
    assert {"Previous star", "Next star"} <= buttons
    assert set(page.dots) == {"111", "222", "333"}
    for sid, dot in page.dots.items():
        star = targets.star(sid)
        assert (float(dot["cx"]), float(dot["cy"])) == sky.hammer(float(star["ra"]), float(star["dec"]))
        assert float(dot["data-dist"]) == pytest.approx(float(star["distance_pc"]) * 3.26156, abs=.006)
        assert dot["data-reports"] == "0" and "data-latest" not in dot
    assert float(page.dots["111"]["r"]) > float(page.dots["333"]["r"])
    fragment = Front(sclient.get("/fragments/activity"))
    for hook in ("home-live", "home-reports"):
        assert page.hooks.count(hook) == fragment.hooks.count(hook) == 1
    assert "data-sky" not in fragment.html and not any(tag == "html" for tag, _ in fragment.tags)
    assert not _leases()


def test_real_receipt_updates_cached_sky_and_fragment_then_disappears(sclient):
    assert "data-latest" not in Front(sclient.get("/explore")).dots["111"]
    cid = _answer(sclient)
    before = _leases()
    href = f"/contributions/{cid}"
    page = Front(sclient.get("/explore"))
    assert page.dots["111"]["data-latest"] == str(cid)
    assert page.dots["111"]["data-reports"] == "1"
    assert "data-latest" not in page.dots["222"]
    for part in (page, Front(sclient.get("/fragments/activity"))):
        assert href in part.links and "/contributors/star-observer" in part.links
        assert "/desk?track=review#brief" in part.links
    assert _leases() == before
    with db.session_scope() as session:
        c = session.get(Contribution, cid)
        c.title = "Estimate <probe-title> & error"
        c.model = "Example <probe-model>"
    for path in ("/explore", "/fragments/activity"):
        screen = Front(sclient.get(path))
        assert "&lt;probe-title&gt;" in screen.html and "&lt;probe-model&gt;" in screen.html
        assert not any(tag.startswith("probe-") for tag, _ in screen.tags)
    with db.session_scope() as session:
        session.get(Contribution, cid).status = "hidden"
    page = Front(sclient.get("/explore"))
    assert "data-latest" not in page.dots["111"] and page.dots["111"]["data-reports"] == "0"
    for part in (page, Front(sclient.get("/fragments/activity"))):
        assert href not in part.links and "probe-title" not in part.html and "probe-model" not in part.html
        assert "/desk?track=review#brief" not in part.links
    assert _leases() == before


def test_latest_reports_are_grouped_by_star_across_families(sclient):
    stamp = utcnow()
    with db.session_scope() as session:
        owner = Contributor(handle="star-author", key_hash="b" * 64)
        session.add(owner)
        session.flush()
        older, newer = [Contribution(contributor_id=owner.id, problem_id=pid, title=pid, summary="Test",
                                     body="Fixture", kind="result", created_at=stamp, status="reviewed")
                        for pid in ("t-acc-111", "t-flash-111")]
        session.add_all([older, newer])
        session.flush()
        older_id, newer_id = older.id, newer.id
    dot = Front(sclient.get("/explore")).dots["111"]
    assert dot["data-reports"] == "2" and dot["data-latest"] == str(newer_id)
    with db.session_scope() as session:
        session.get(Contribution, newer_id).status = "withdrawn"
    dot = Front(sclient.get("/explore")).dots["111"]
    assert dot["data-reports"] == "1" and dot["data-latest"] == str(older_id)


def test_sky_name_escapes_text_and_attributes(sclient, monkeypatch):
    name = 'Star "One" <probe-name> & companion'
    monkeypatch.setitem(targets.star("111"), "common_name", name)
    sky.chart.cache_clear()
    try:
        page = Front(sclient.get("/explore"))
        assert page.dots["111"]["data-name"] == name
        assert not any(tag == "probe-name" for tag, _ in page.tags)
    finally:
        sky.chart.cache_clear()


def test_fragment_refresh_is_independent_of_chart_and_reservations(sclient, monkeypatch):
    def unexpected(*args):
        pytest.fail("The activity fragment must not render or query the sky")

    monkeypatch.setattr(sky, "survey_map", unexpected)
    with db.session_scope() as session:
        session.add(Contributor(handle="recent-reader", key_hash="r" * 64, last_seen=utcnow() - timedelta(minutes=5)))
    active = Front(sclient.get("/fragments/activity"))
    assert any("connected" in a.get("class", "").split() for _, a in active.tags)
    assert "recent-reader" not in active.html
    with db.session_scope() as session:
        session.scalar(select(Contributor)).last_seen = utcnow() - timedelta(hours=1)
    inactive = Front(sclient.get("/fragments/activity"))
    assert not any("connected" in a.get("class", "").split() for _, a in inactive.tags)
    assert not _leases()


def test_radio_identity_is_separate_from_work_and_inherits_holds(sclient, monkeypatch):
    monkeypatch.setattr(targets, "radio_coverage", lambda: {"111": [{"status": "exact_id"}]})
    with db.session_scope() as session:
        session.add(Problem(id="t-radio-111", parent_id="radio-test-problem", title="Radio check", area="radio",
                            kind="data-analysis", statement="Inspect this target.", contract="reviewed-argument"))
    page = Front(sclient.get("/explore"))
    assert page.dots["111"]["data-match"] == "exact_id" and page.dots["111"]["data-entries"] == "1"
    assert page.dots["111"]["data-reports"] == "0" and "data-latest" not in page.dots["111"]
    layers = {a["data-layer"]: a["aria-pressed"] for tag, a in page.tags if tag == "button" and "data-layer" in a}
    assert layers == {"radio": "true", "reports": "false"}
    cid = _answer(sclient)
    with db.session_scope() as session:
        session.get(Problem, "radio-test-problem").status = "held"
    page = Front(sclient.get("/explore"))
    assert not page.dots["111"]["data-match"] and "data-latest" not in page.dots["111"]
    assert f"/contributions/{cid}" not in Front(sclient.get("/fragments/activity")).links
