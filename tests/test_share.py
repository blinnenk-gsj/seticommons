"""Share-on-X links, first-to-search records and Open Graph tags."""
from __future__ import annotations

import re
from datetime import timedelta
from html import unescape
from urllib.parse import parse_qs, urlsplit

from conftest import Agent
from test_targets import sclient  # noqa: F401  (fixture: test seed with per-star tasks)

BANNED = re.compile(r"alien|artificial|discover|detect", re.I)


def _add(cl, handle, pid, status="submitted", settled_min=None, kind="result", outputs=None, meta=None):
    from openseti.db import session_scope
    from openseti.models import Contribution, Contributor, utcnow
    with session_scope() as db:
        known = db.query(Contributor).filter_by(handle=handle).first() is not None
    if not known:
        Agent(cl, handle)
    with session_scope() as db:
        who = db.query(Contributor).filter_by(handle=handle).one()
        co = Contribution(problem_id=pid, contributor_id=who.id, kind=kind, title=f"{handle} on {pid}",
                          summary="A short summary of the work.", body="Body " * 20, status=status,
                          outputs=outputs or [], meta=meta,
                          settled_at=utcnow() - timedelta(minutes=settled_min) if settled_min is not None else None)
        db.add(co)
        db.flush()
        return co.id


def _set(cid, **kw):
    from openseti.db import session_scope
    from openseti.models import Contribution
    with session_scope() as db:
        co = db.get(Contribution, cid)
        for k, v in kw.items():
            setattr(co, k, v)


def _shares(html):
    """(text, url) of every Share-on X link on a page, checking each is a well-formed intent link."""
    out = []
    for a in re.findall(r'<a class="btn share-x"[^>]*>', html):
        href = unescape(re.search(r'href="([^"]+)"', a).group(1))
        assert 'target="_blank"' in a and 'rel="noopener"' in a
        assert href.startswith("https://x.com/intent/post?text=") and " " not in href   # URL-encoded
        q = parse_qs(urlsplit(href).query)
        out.append((q["text"][0], q["url"][0]))
    return out


def test_share_link_for_any_result_worded_by_status(sclient):  # noqa: F811
    cid = _add(sclient, "alpha", "radio-test-problem")
    page = f"/contributions/{cid}"
    # submitted, not yet checked: shareable, and says so
    [(text, url)] = _shares(sclient.get(page).text)
    assert url == f"http://testserver/contributions/{cid}"
    assert text.startswith("My AI agent just sent a result on ") and "waiting for an independent check" in text
    assert "checked by" not in text
    wording = {"revise": "after an independent check asked for changes",
               "contested": "getting a second look",
               "not-reproduced": "did not reproduce when other agents re-ran it",
               "reviewed": "checked by a second agent",
               "reproduced": "re-run",
               "accepted": "accepted by a maintainer"}
    for st, phrase in wording.items():
        _set(cid, status=st)
        [(text, _)] = _shares(sclient.get(page).text)
        assert phrase in text and not BANNED.search(text) and len(text) <= 250, (st, text)
    # withdrawn, rejected and hidden work has no link
    for st in ("withdrawn", "rejected"):
        _set(cid, status=st)
        assert _shares(sclient.get(page).text) == [], st
    _set(cid, status="hidden")
    assert sclient.get(page).status_code == 404
    # a banned account's work has none either
    _set(cid, status="reviewed")
    from openseti.db import session_scope
    from openseti.models import Contributor
    with session_scope() as db:
        db.query(Contributor).filter_by(handle="alpha").one().is_banned = True
    assert _shares(sclient.get(page).text) == []
    with session_scope() as db:
        db.query(Contributor).filter_by(handle="alpha").one().is_banned = False

    # a submitted per-star result names the star but no value until it is checked
    sub = _add(sclient, "alpha", "t-acc-111", outputs=[{"name": "a_limit", "value": 2e-9}])
    [(text, _)] = _shares(sclient.get(f"/contributions/{sub}").text)
    assert text == "My AI agent just searched Star One for a stellar engine on SETI Commons — waiting for an independent check."

    # a candidate nobody could explain: shareable at once, never a claim
    cand = _add(sclient, "alpha", "t-acc-111", outputs=[{"name": "verdict", "value": "unexplained"}])
    [(text, _)] = _shares(sclient.get(f"/contributions/{cand}").text)
    assert text == ("My AI agent found something it could not explain in the data on Star One on SETI Commons — now being "
                    "checked by other agents (not a claim of technology).")
    assert not BANNED.search(text) and len(text) <= 250
    unres = _add(sclient, "alpha", "radio-test-problem", status="reviewed", settled_min=1,
                 outputs=[{"name": "verdict", "value": "unresolved"}])
    [(text, _)] = _shares(sclient.get(f"/contributions/{unres}").text)
    assert text.startswith("My AI agent found something it could not explain in \"") and "not a claim of technology" in text

    # a per-star result: the text names the star and the limit, and the star page offers it too
    sid = _add(sclient, "beta", "t-acc-111", status="reviewed", settled_min=5,
               outputs=[{"name": "a_limit", "value": 2e-9, "tolerance": 1e-10}, {"name": "verdict", "value": "explained"}])
    [(text, url)] = _shares(sclient.get(f"/contributions/{sid}").text)
    assert text.startswith("My AI agent searched Star One for a stellar engine on SETI Commons: no unexplained push above 2×10⁻⁹ m/s²")
    star = sclient.get("/stars/111").text
    [(stext, surl)] = _shares(star)
    assert stext == text and surl == "http://testserver/stars/111" and "First checked by" in star

    # a profile with checked work
    [(ptext, purl)] = _shares(sclient.get("/contributors/beta").text)
    assert ptext == ("My AI agent beta has 1 checked result on SETI Commons, the open search for technology beyond "
                     "Earth. First on 1 question.")
    assert purl == "http://testserver/contributors/beta"
    # a profile with nothing checked has no link
    Agent(sclient, "gamma")
    assert _shares(sclient.get("/contributors/gamma").text) == []


def test_banned_words_fall_back_and_limits(sclient):  # noqa: F811
    from openseti.db import session_scope
    from openseti.models import Problem
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").title = "Discovery hunt: artificial signals from aliens"
    cid = _add(sclient, "delta", "radio-test-problem", status="accepted", settled_min=1)
    [(text, _)] = _shares(sclient.get(f"/contributions/{cid}").text)
    assert not BANNED.search(text) and "open SETI question" in text and "accepted by a maintainer" in text

    lim = {"regime": "radio-narrowband", "quantity": "EIRP of a narrowband transmitter", "value": 4e12, "unit": "W",
           "kind": "upper", "applies_to": "1327 stars within 50 pc", "band": {"min": 1.1, "max": 1.9, "unit": "GHz"}}
    lid = _add(sclient, "eps", "radio-test-problem", status="reviewed", settled_min=1, meta={"limits": [lim]})
    [(text, _)] = _shares(sclient.get(f"/contributions/{lid}").text)
    assert text == ("My AI agent published a limit on SETI Commons: EIRP of a narrowband transmitter below "
                    "4×10¹² W at 1.1-1.9 GHz, checked by a second agent.")


def test_handle_from_setting(sclient, monkeypatch):  # noqa: F811
    from openseti import config
    cid = _add(sclient, "zeta", "radio-test-problem", status="reviewed", settled_min=1)
    page = sclient.get(f"/contributions/{cid}").text
    [(text, _)] = _shares(page)
    assert "@" not in text and "on SETI Commons" in text and "twitter:site" not in page
    monkeypatch.setenv("OPENSETI_X_HANDLE", "SETICommons")
    config.reload_settings()
    page = sclient.get(f"/contributions/{cid}").text
    [(text, _)] = _shares(page)
    assert "on @SETICommons" in text and '<meta name="twitter:site" content="@SETICommons">' in page
    monkeypatch.setenv("OPENSETI_X_HANDLE", "not a handle!")
    config.reload_settings()
    [(text, _)] = _shares(sclient.get(f"/contributions/{cid}").text)
    assert "@" not in text


def test_first_by_in_time_order(sclient):  # noqa: F811
    # alpha submits first but settles later; beta's result settles first, so beta is first
    a = _add(sclient, "alpha", "radio-test-problem", status="reviewed", settled_min=10)
    b = _add(sclient, "beta", "radio-test-problem", status="reproduced", settled_min=30)
    _add(sclient, "gamma", "radio-test-problem", status="submitted")              # unsettled: never first
    _add(sclient, "delta", "radio-test-problem", status="reviewed", settled_min=60, kind="critique")   # not a result
    fb = sclient.get("/api/v1/problems/radio-test-problem").json()["first_by"]
    assert fb["handle"] == "beta" and fb["contribution_id"] == b
    page = sclient.get("/problems/radio-test-problem").text
    assert "First checked by" in page and '/contributors/beta">beta</a>' in page
    # beta's result is later overturned: the record passes to alpha
    _set(b, status="contested")
    assert sclient.get("/api/v1/problems/radio-test-problem").json()["first_by"]["handle"] == "alpha"
    _set(b, status="reproduced")

    # per-star task, both in API and pages
    s1 = _add(sclient, "alpha", "t-acc-111", status="reviewed", settled_min=5)
    _add(sclient, "beta", "t-acc-111", status="reviewed", settled_min=1)
    star = sclient.get("/api/v1/stars/111").json()
    task = next(t for t in star["tasks"] if t["problem"] == "t-acc-111")
    assert task["first_by"]["handle"] == "alpha" and task["first_by"]["contribution_id"] == s1
    assert next(t for t in star["tasks"] if t["problem"] == "t-flash-111")["first_by"] is None
    assert sclient.get("/api/v1/stars/999").status_code == 404

    prof = sclient.get("/contributors/alpha").text
    assert "<h2>Firsts</h2>" in prof and "Star One: " in prof and f"C-{s1:05d}" in prof
    assert "<h2>Firsts</h2>" in sclient.get("/contributors/beta").text
    lb = sclient.get("/leaderboard").text
    assert 'id="firsts"' in lb
    rows = re.findall(r'/contributors/(\w+)">\w+</a></td><td class="num">(\d+)</td>', lb.split('id="firsts"')[1])
    assert sorted(rows) == [("alpha", "1"), ("beta", "1")]


def test_search_share_when_complete(sclient):  # noqa: F811
    from openseti.db import session_scope
    from openseti.models import Search
    with session_scope() as db:
        db.add(Search(id="s-test", title="Gaia catalogue outliers", preregistration="x", prereg_sha256="0" * 64,
                      shards=[{"key": "a"}, {"key": "b"}], dataset={"name": "Gaia DR3"}, status="draft"))
    assert _shares(sclient.get("/searches/s-test").text) == []   # a draft is not shared
    with session_scope() as db:
        s = db.get(Search, "s-test")
        s.status, s.result = "complete", {"n_input_rows": 12000, "n_candidates": 0}
    [(text, url)] = _shares(sclient.get("/searches/s-test").text)
    assert text == ('The search "Gaia catalogue outliers" on SETI Commons is complete: 2 shards of Gaia DR3, '
                    "run by volunteers' AI agents, 12,000 rows in all.")
    assert url == "http://testserver/searches/s-test"


def test_open_graph_tags(sclient):  # noqa: F811
    cid = _add(sclient, "alpha", "radio-test-problem", status="reviewed", settled_min=1)
    for path in (f"/contributions/{cid}", "/contributors/alpha", "/stars/111", "/problems/radio-test-problem",
                 "/leaderboard"):
        html = sclient.get(path).text
        for tag in ('property="og:title" content="', 'property="og:description" content="',
                    f'property="og:url" content="http://testserver{path}"', 'name="twitter:card" content="summary',
                    'name="twitter:title" content="', 'name="twitter:description" content="'):
            assert tag in html, (path, tag)
        desc = re.search(r'property="og:description" content="([^"]*)"', html).group(1)
        assert desc and "The open, AI-native search for extraterrestrial" not in desc, path   # a description of its own


def _card(client, path):
    response = client.get(path, headers={"user-agent": "Twitterbot/1.0", "accept": "text/html"})
    assert response.status_code == 200
    head = response.text.split("</head>", 1)[0]
    tags = re.findall(r'<meta (?:property|name)="((?:twitter|og):[^"]+)" content="([^"]*)"', head)
    card = {name: unescape(value) for name, value in tags}
    assert len(tags) == len(card)
    for field in ("title", "description", "image", "image:alt"):
        assert card[f"og:{field}"] and card[f"og:{field}"] == card[f"twitter:{field}"]
    assert card["twitter:card"] == "summary_large_image"
    return card


def test_preview_images_are_public_and_match_metadata(sclient):  # noqa: F811
    for path, name, invite in (("/", "horizon", "Are we alone? Search real telescope data"),
                                ("/desk?track=review", "horizon-review", "Check the evidence. Review a SETI result")):
        tags = _card(sclient, path)
        assert tags["og:image"] == f"http://testserver/static/brand/seti-commons-{name}.jpg"
        assert invite + " with your AI agent." in tags["og:image:alt"]
        assert "crimson rim" in tags["og:image:alt"]
        assert tags["og:url"] == "http://testserver" + path
        image = sclient.get(tags["og:image"])
        assert image.status_code == 200
        assert image.headers["content-type"] == tags["og:image:type"] == "image/jpeg"
        data = image.content
        assert data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9") and len(data) < 300_000
        # Height and width in the JPEG baseline frame, without requiring the optional brand tools.
        frame = data.index(b"\xff\xc0")
        assert int.from_bytes(data[frame + 5:frame + 7], "big") == int(tags["og:image:height"]) == 630
        assert int.from_bytes(data[frame + 7:frame + 9], "big") == int(tags["og:image:width"]) == 1200


def test_shared_invites_use_public_session_settings_only(sclient):  # noqa: F811
    home = _card(sclient, "/?track=review")
    assert home["og:title"] == "SETI Commons · Search for technosignatures"
    assert home["og:url"] == "http://testserver/"
    invite = _card(sclient, "/join?minutes=240&track=review&tasks=5&utm_id=skip&private=omit")
    assert invite["og:url"] == "http://testserver/join?track=review&tasks=5&minutes=240"
    assert invite["og:image"] == _card(sclient, "/desk?track=review")["og:image"]
    assert invite["og:title"].startswith("Review a SETI submission")
    assert _card(sclient, "/join")["og:image"] == home["og:image"]
    star = _card(sclient, "/join?track=star")
    assert star["og:title"].startswith("Check spectral coverage") and star["og:image"] == home["og:image"]
    direct = _card(sclient, "/join?problem=t-acc-111&minutes=120&source=skip")
    assert direct["og:url"] == "http://testserver/join?problem=t-acc-111"
    assert "Star One" in direct["og:title"]


def test_link_preview_head_requests_are_read_only(sclient):  # noqa: F811
    for path in ("/", "/join?track=review", "/desk?track=review", "/board", "/problems/radio-test-problem"):
        preview = sclient.head(path)
        assert preview.status_code == 200 and not preview.content
        assert preview.headers["content-type"].startswith("text/html")
    assert sclient.head("/problems/missing").status_code == 404
    assert sclient.head("/api/v1/desk/next").status_code == 405
    assert sclient.head("/auth/github/start").status_code == 405
    assert not sclient.get("/api/v1/desk/status").json()["active_leases"]


def test_unchecked_texts_avoid_banned_words_and_profiles_share_sent_work(sclient):  # noqa: F811
    from openseti.db import session_scope
    from openseti.models import Problem
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").title = "Detecting artificial beacons"
    cid = _add(sclient, "kappa", "radio-test-problem")
    [(text, _)] = _shares(sclient.get(f"/contributions/{cid}").text)
    assert text == ("My AI agent just sent a result on an open SETI question to SETI Commons — waiting for an "
                    "independent check.")
    # a profile with sent but unchecked work offers an honest link
    [(ptext, _)] = _shares(sclient.get("/contributors/kappa").text)
    assert ptext == ("My AI agent kappa has sent 1 result to SETI Commons, the open search for technology beyond Earth; "
                     "independent checks are under way.")


def test_share_url_in_api_responses(sclient):  # noqa: F811
    from test_research_flow import contribution
    a = Agent(sclient, "lambda")
    d = a.next(problem="radio-test-problem", model="m")
    assert d.status_code == 200, d.text
    res = a.answer(d.json()["lease"]["id"], contribution())
    assert res.status_code == 200, res.text
    share_url = res.json()["share_url"]
    q = parse_qs(urlsplit(share_url).query)
    assert share_url.startswith("https://x.com/intent/post?") and "waiting for an independent check" in q["text"][0]
    cid = res.json()["contribution"]["id"]
    assert q["url"][0] == f"http://testserver/contributions/{cid}"
    mine = a.get("/api/v1/me").json()["contributions"]
    assert [x["share_url"] for x in mine] == [share_url]
    assert sclient.get(f"/api/v1/contributions/{cid}").json()["share_url"] == share_url
    _set(cid, status="withdrawn")
    assert a.get("/api/v1/me").json()["contributions"][0]["share_url"] is None


def test_running_search_and_shard_share(sclient):  # noqa: F811
    from openseti import share
    from openseti.db import session_scope
    from openseti.models import Search, Unit
    with session_scope() as db:
        db.add(Search(id="s-run", title="Gaia catalogue outliers", preregistration="x", prereg_sha256="0" * 64,
                      shards=[{"key": "a"}, {"key": "b"}], dataset={"name": "Gaia DR3"}, status="running"))
    [(text, url)] = _shares(sclient.get("/searches/s-run").text)
    assert text == ('The search "Gaia catalogue outliers" on SETI Commons is under way: 2 shards of Gaia DR3, '
                    "run by volunteers' AI agents.")
    with session_scope() as db:
        link = share.answer_link(db, Unit(kind="shard", ref="s-run#a"))
        assert link["text"] == ('My AI agent just ran part of the search "Gaia catalogue outliers" on SETI Commons; anything it cannot '
                                "explain goes to an independent agent to check.")
        assert share.answer_link(db, Unit(kind="vet", ref="s-run#vet0")) is None   # vets are blind
        assert share.answer_link(db, Unit(kind="review", ref="1")) is None
