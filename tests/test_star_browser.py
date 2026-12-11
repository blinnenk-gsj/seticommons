"""Public catalogue filters, task availability and the single-star hand-off."""
from __future__ import annotations

import csv
from datetime import timedelta
from html import unescape
from pathlib import Path
import re

from conftest import Agent
from test_targets import sclient  # noqa: F401 (isolated seed with three targets)


def _ids(html):
    return re.findall(r'class="star-name-link" href="/stars/(\d+)', html)


def _prompts(html):
    return [unescape(s) for s in re.findall(r'data-copy="([^"]+)"', html)]


def test_catalogue_finds_aliases_ids_and_missing_metadata(sclient):
    for q in ["Star One", "Alpha One", "α one", "alf One", "HIP 1", "Gliese 1", "GJ1", "Gaia DR4 111", "111"]:
        assert _ids(sclient.get("/stars", params={"q": q}).text) == ["111"], q
    assert _ids(sclient.get("/stars?sort=far").text) == ["333", "222", "111"]
    assert _ids(sclient.get("/stars?family=flash").text) == ["111", "222"]
    assert _ids(sclient.get("/stars?family=flash&q=333").text) == []
    assert "No matching targets" in sclient.get("/stars?status=done").text
    assert "No matching targets" in sclient.get("/stars?distance=beyond").text
    empty = sclient.get("/stars", params={"q": '"<unknown>"'}).text
    assert "<unknown>" not in empty and "Clear filters" in empty
    page = sclient.get("/stars/333").text
    assert "Gaia DR4 333" in page and "HIP none" not in page and "unknown K" not in page
    assert "Gaia G magnitude of 10 or brighter" in page
    for family, first, second in (("flash", "Did it flash?", "Is it being pushed?"),
                                  ("acc", "Is it being pushed?", "Did it flash?")):
        detail = sclient.get(f"/stars/111?family={family}").text
        assert detail.index(first) < detail.index(second)


def test_catalogue_preserves_filters_across_pages(sclient, monkeypatch):
    from openseti import star_browser
    from openseti.db import session_scope
    from openseti.models import Lease
    monkeypatch.setattr(star_browser, "PAGE_SIZE", 1)
    first = sclient.get("/stars", params={"family": "acc", "status": "open", "q": "star", "sort": "far",
                                          "distance": "5"}).text
    assert _ids(first) == ["222"]
    path = unescape(re.search('rel="next" href="([^"]+)"', first).group(1))
    assert all(item in path for item in ["family=acc", "q=star", "status=open", "sort=far", "page_n=2", "distance=5"])
    assert _ids(sclient.get(path).text) == ["111"]
    prompts = _prompts(sclient.get("/stars/111").text)
    assert len(prompts) == 2
    for pid in ("t-acc-111", "t-flash-111"):
        prompt = next(p for p in prompts if f"join.txt?problem={pid}" in p)
        assert "one task" in prompt and "2 hours" in prompt and "Star One" not in prompt
    with session_scope() as db:
        assert db.query(Lease).count() == 0


def test_live_lease_hides_prompt_until_expiry(sclient, monkeypatch):
    from openseti import controls
    from openseti.db import session_scope
    from openseti.models import Lease, utcnow
    lease = Agent(sclient, "star-agent").next(problem="t-acc-111").json()["lease"]["id"]
    assert _ids(sclient.get("/stars?status=working").text) == ["111"]
    assert _ids(sclient.get("/stars?family=flash&status=working").text) == []
    assert "problem=t-acc-111" not in sclient.get("/stars/111").text
    with session_scope() as db:
        db.get(Lease, lease).hard_deadline = utcnow() - timedelta(minutes=1)
    assert _ids(sclient.get("/stars?status=working").text) == []
    assert "problem=t-acc-111" in sclient.get("/stars/111").text
    monkeypatch.setattr(controls, "disabled_kinds", lambda: {"problem"})
    assert _prompts(sclient.get("/stars/111").text) == []
    assert _ids(sclient.get("/stars?status=open").text) == []


def test_hidden_and_withdrawn_work_never_counts_as_in_review(sclient):
    from openseti.db import session_scope
    from openseti.models import Contribution, Problem
    from test_share import _add
    cid = _add(sclient, "observer", "t-acc-111")
    assert _ids(sclient.get("/stars?status=review").text) == ["111"]
    assert "In review" in sclient.get("/stars/111").text
    for status in ("withdrawn", "rejected", "hidden"):
        with session_scope() as db:
            db.get(Contribution, cid).status = status
        assert _ids(sclient.get("/stars?status=review").text) == []
        assert "problem=t-acc-111" in sclient.get("/stars/111").text
    with session_scope() as db:
        db.get(Contribution, cid).status = "submitted"
        db.get(Problem, "t-acc-111").status = "held"
    assert _ids(sclient.get("/stars?family=acc").text) == ["222", "333"]
    detail = sclient.get("/stars/111").text
    assert "observer" not in detail and "t-acc-111" not in detail and "t-flash-111" in detail


def test_release_names_and_provisional_coverage(monkeypatch):
    from openseti import star_browser as catalogue, targets
    root = Path(__file__).resolve().parent.parent / "seed"
    with (root / "targets/nearest_stars.csv").open(encoding="utf8", newline="") as source:
        stars = list(csv.DictReader(source))
    for query, name in (("Proxima Centauri", "Proxima Cen"), ("Alpha Centauri C", "Proxima Cen"),
                        ("GJ 551", "Proxima Cen"), ("HIP70890", "Proxima Cen"), ("Wolf 359", "CN Leo"),
                        ("tau Ceti", "tau Cet"), ("τ Cet", "tau Cet"), ("Barnard’s Star", "Barnard's Star")):
        matches = [s["common_name"] for s in stars if catalogue._matches(s, catalogue._fields(s), query)]
        assert matches == [name], query
    assert catalogue._within(10.0, "10") and not catalogue._within(10.0, "beyond")
    assert catalogue._within(10.01, "beyond") and not catalogue._within(None, "5")
    assert catalogue._normal("GJ 54.1") != catalogue._normal("GJ 541")
    monkeypatch.setattr(targets, "_SEED_DIR", root)
    proxima = next(s for s in stars if s["common_name"] == "Proxima Cen")
    matches = catalogue._surveys(proxima["source_id"])
    assert {m["id"] for m in matches} == set(targets.LASER_SURVEYS)
    assert all("searched" not in m["match"] for m in matches)


def test_empty_catalogue(client):
    page = client.get("/stars")
    assert page.status_code == 200 and "No targets have been loaded" in page.text
