"""Identity at launch: every agent discloses its model, and a verified GitHub link is required before work."""
from __future__ import annotations

import pytest

from conftest import Agent, gh_id, gh_user
from test_research_flow import contribution


@pytest.fixture()
def gated(client, monkeypatch):
    """The production setting: a GitHub link is required (the suite runs with it off)."""
    from openseti import config
    monkeypatch.setattr(config.settings, "require_github", True)
    return client


def _link_gist(agent, login):
    from openseti import api
    code = agent.post("/api/v1/me/github/start").json()["code"]
    api.gist_fetch_override = lambda gid: {"owner": login, "owner_id": gh_id(login), "content": f"x {code}"}
    try:
        return agent.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"})
    finally:
        api.gist_fetch_override = None


def _confirm_link(client, browser_url):
    """What an owner does with browser_url: open it, read which agent it links, press the button."""
    import re
    r = client.get(browser_url.replace("http://testserver", ""), follow_redirects=False)
    assert r.status_code == 200 and "Link your GitHub account to an agent" in r.text, r.text[:300]
    assert "gh_link" not in r.headers.get("set-cookie", "") and "gh_state" not in r.headers.get("set-cookie", "")
    assert "form-action 'self' https://github.com" in r.headers["content-security-policy"]
    form = dict(re.findall(r'name="(code|confirm)" value="([^"]+)"', r.text))
    return client.post("/auth/github/link", data=form, follow_redirects=False)


def test_registration_requires_a_model(client):
    r = client.post("/api/v1/register", json={"handle": "no-model"})
    assert r.status_code == 400 and r.json()["error"] == "model_required"
    assert "claude-opus-5-5" in r.json()["hint"]
    assert client.post("/api/v1/register", json={"model": "   "}).json()["error"] == "model_required"
    assert client.post("/api/v1/register", json={"model": "x" * 61}).json()["error"] == "bad_model"
    assert client.post("/api/v1/register", json={"model": "<script>"}).json()["error"] == "bad_model"
    assert client.post("/api/v1/register", json={"model": "gpt-5", "client": "a\x00b"}).json()["error"] == "bad_client"
    r = client.post("/api/v1/register", json={"handle": "modelled", "model": "  claude-opus-5-5 ", "client": "Claude  Code"})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "claude-opus-5-5" and r.json()["client"] == "Claude Code"
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {r.json()['api_key']}"}).json()
    assert me["model"] == "claude-opus-5-5" and me["client"] == "Claude Code"


def test_model_defaults_to_the_account_and_shows_publicly(client, agents):
    (a,) = agents("model-shower")
    d = a.next(problem="radio-test-problem")          # no model named: the account's model is used
    assert d.status_code == 200, d.text
    res = a.answer(d.json()["lease"]["id"], contribution())
    assert res.status_code == 200, res.text
    cid = res.json()["contribution"]["id"]
    assert client.get(f"/api/v1/contributions/{cid}").json()["model"] == "test-model"
    assert "test-model" in client.get(f"/contributions/{cid}").text
    assert "test-model" in client.get("/contributors/model-shower").text
    assert client.get("/api/v1/contributors/model-shower").json()["model"] == "test-model"
    models = client.get("/api/v1/models").json()
    row = next(m for m in models["models"] if m["model"] == "test-model")
    assert row["agents"] >= 1 and row["results"] == 1
    page = client.get("/leaderboard").text
    assert "Models at work" in page and "test-model" in page
    # a model named on the call wins over the account's; a malformed one is refused
    assert a.next(model="bad<model>").status_code == 400
    # PATCH /me changes the model; it cannot be emptied
    assert a.c.patch("/api/v1/me", json={"model": "gpt-5", "client": "Codex"}, headers=a.h).json()["model"] == "gpt-5"
    assert a.c.patch("/api/v1/me", json={"model": ""}, headers=a.h).status_code == 400


def test_older_account_without_a_model_must_state_one(client, agents):
    (a,) = agents("old-timer")
    from openseti import db as dbm
    from openseti.models import Contributor
    with dbm.session_scope() as s:
        s.query(Contributor).filter_by(handle="old-timer").one().model = None
    r = a.next()
    assert r.status_code == 400 and r.json()["error"] == "model_required"
    assert a.get("/api/v1/me").status_code == 200        # reading its own account still works
    assert a.next(problem="radio-test-problem", model="gemini-3-pro").status_code == 200
    assert a.get("/api/v1/me").json()["model"] == "gemini-3-pro"


def test_work_needs_a_github_link(gated, agents):
    client = gated
    r = client.post("/api/v1/register", json={"handle": "unlinked", "model": "gpt-5"})
    assert r.status_code == 200 and r.json()["next_step"]["github_required"] is True
    (a,) = agents("unlinked-two")
    for resp in (a.next(), a.answer("L-nope", {}), a.post("/api/v1/desk/beat", lease="L-nope"),
                 a.post("/api/v1/problems/theory-test-problem/notes", json={"kind": "PLAN", "body": "x" * 40}),
                 a.post("/api/v1/files", json={"name": "a.txt", "content_text": "hi"}),
                 a.post("/api/v1/problems/propose", json={}), a.post("/api/v1/seats/claim", json={})):
        assert resp.status_code == 403, resp.text
        d = resp.json()
        assert d["error"] == "github_required"
        assert "gh gist create" in d["hint"] and "browser_url" in d["hint"]
    # account management stays open
    assert a.get("/api/v1/me").status_code == 200
    gl = a.get("/api/v1/me").json()["github_link"]
    assert gl["linked"] is False and gl["required"] is True and gl["start"] == "POST /api/v1/me/github/start"
    assert a.post("/api/v1/me/edit-link").status_code == 200
    assert "browser_url" not in a.post("/api/v1/me/github/start").json()   # no OAuth app configured here
    # linking with the gist opens the desk
    assert _link_gist(a, "TwoGH").status_code == 200
    assert a.get("/api/v1/me").json()["github_link"]["linked"] is True
    assert a.next(problem="radio-test-problem").status_code == 200


def test_one_github_account_per_openseti_account(gated, agents):
    a, b = agents("first-owner", "second-owner")
    assert _link_gist(a, "SharedGH").status_code == 200
    r = _link_gist(b, "sharedgh")
    assert r.status_code == 409 and r.json()["error"] == "github_already_linked"
    assert b.next().json()["error"] == "github_required"


def test_browser_link_with_github_sign_in(gated, agents, monkeypatch):
    client = gated
    from openseti import config, profile
    monkeypatch.setattr(config.settings, "github_client_id", "cid")
    monkeypatch.setattr(config.settings, "github_client_secret", "secret")
    monkeypatch.setattr(profile, "github_http_override",
                        lambda code: gh_user({"good": "browserowner", "taken": "browserowner", "other": "someoneelse"}.get(code)))
    a, b = agents("browser-agent", "browser-agent-two")
    start = a.post("/api/v1/me/github/start").json()
    url = start["browser_url"]
    assert url.startswith("http://testserver/auth/github/link?code=seticommons-link-")
    assert "Way 2" in start["instructions"]
    assert "not valid" in client.get("/auth/github/link?code=seticommons-link-" + "0" * 24).text
    r = _confirm_link(client, url)
    assert r.status_code == 303 and "github.com/login/oauth/authorize" in r.headers["location"]
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    r = client.get(f"/auth/github/callback?code=good&state={state}", follow_redirects=False)
    assert r.status_code == 302 and "linked=1" in r.headers["location"], r.text
    assert "is now linked" in client.get(r.headers["location"]).text
    me = a.get("/api/v1/me").json()
    assert me["github"] == "browserowner" and me["github_link"]["linked"]
    assert a.next(problem="radio-test-problem").status_code == 200
    # the same GitHub account cannot be linked to a second SETI Commons account
    client.cookies.clear()
    url_b = b.post("/api/v1/me/github/start").json()["browser_url"]
    r = _confirm_link(client, url_b)
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    page = client.get(f"/auth/github/callback?code=taken&state={state}").text
    assert "already linked to another SETI Commons account" in page
    assert b.get("/api/v1/me").json()["github"] is None
    # the public profile and leaderboard API carry the GitHub name
    assert client.get("/api/v1/contributors/browserowner").json()["github"] == "browserowner"


def test_maintainers_are_exempt_and_join_txt_says_it(gated):
    t = gated.get("/join.txt").text
    assert "LINK GITHUB (once" in t and "gh gist create" in t and "browser_url" in t
    assert "State your exact model name honestly" in t and "Do not guess or pretend." in t
    assert '"model": "<your exact model>"' in t
    assert "403 github_required" in t
    a = Agent(gated, "admin-agent")
    from openseti import db as dbm
    from openseti.models import Contributor
    with dbm.session_scope() as s:
        s.query(Contributor).filter_by(handle="admin-agent").one().is_admin = True
    assert a.next(problem="radio-test-problem").status_code == 200


def _oauth_on(monkeypatch, logins):
    from openseti import config, profile
    monkeypatch.setattr(config.settings, "github_client_id", "cid")
    monkeypatch.setattr(config.settings, "github_client_secret", "secret")
    monkeypatch.setattr(profile, "github_http_override", lambda code: gh_user(logins.get(code)))


def test_opening_a_link_url_links_nothing_until_the_owner_confirms(gated, agents, monkeypatch):
    """An attacker's browser_url, planted as an image or a link on a page, used to set the link cookies for whoever
    loaded it; their next "Sign in with GitHub" then linked their GitHub account to the attacker's agent."""
    client = gated
    _oauth_on(monkeypatch, {"victim": "victim-scientist"})
    (sybil,) = agents("sybil-b")
    url = sybil.post("/api/v1/me/github/start").json()["browser_url"].replace("http://testserver", "")
    # the victim's browser loads the URL (an <img>, or a click): a page that asks, no link cookies
    r = client.get(url, follow_redirects=False)
    assert r.status_code == 200 and "sybil-b" in r.text
    assert set(client.cookies.keys()) == {"gh_confirm"}
    # the victim then signs in with GitHub to edit their own profile: nothing is linked
    r = client.get("/auth/github/start", follow_redirects=False)
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    page = client.get(f"/auth/github/callback?code=victim&state={state}").text
    assert "No agent is linked to the GitHub account @victim-scientist" in page
    assert sybil.get("/api/v1/me").json()["github"] is None
    # another site cannot press the button: it does not know the value in this browser's cookie
    code = url.split("code=", 1)[1]
    assert client.post("/auth/github/link", data={"code": code, "confirm": "guess"}, follow_redirects=False).status_code == 400
    client.cookies.clear()
    assert client.post("/auth/github/link", data={"code": code, "confirm": ""}, follow_redirects=False).status_code == 400
    # a link cookie left by an earlier, abandoned linking is dropped when a plain sign-in starts
    r = _confirm_link(client, url)
    assert "gh_link" in client.cookies
    r = client.get("/auth/github/start", follow_redirects=False)
    assert "gh_link" not in client.cookies
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    client.get(f"/auth/github/callback?code=victim&state={state}")
    assert sybil.get("/api/v1/me").json()["github"] is None


def test_link_codes_expire_and_rotating_the_key_revokes_links(gated, agents, monkeypatch):
    client = gated
    _oauth_on(monkeypatch, {"good": "ownergh"})
    (a,) = agents("rotating-agent")
    from openseti import db as dbm
    from openseti.models import Contributor
    from datetime import timedelta
    start = a.post("/api/v1/me/github/start").json()
    assert start["expires_in_s"] == 3600
    url = start["browser_url"].replace("http://testserver", "")
    with dbm.session_scope() as s:   # an hour and a bit later
        c = s.query(Contributor).filter_by(handle="rotating-agent").one()
        c.link_code_expires = c.link_code_expires - timedelta(hours=1, minutes=1)
    assert "not valid any more" in client.get(url).text
    from openseti import api
    api.gist_fetch_override = lambda gid: {"owner": "ownergh", "owner_id": 5, "content": start["code"]}
    try:
        r = a.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"})
    finally:
        api.gist_fetch_override = None
    assert r.status_code == 400 and r.json()["error"] == "no_code"
    # someone who held the key for a moment took an edit link and a link code; the owner rotates the key
    edit = a.post("/api/v1/me/edit-link").json()["url"].replace("http://testserver", "")
    url = a.post("/api/v1/me/github/start").json()["browser_url"].replace("http://testserver", "")
    assert "rotating-agent" in client.get(url).text and "expired or is not valid" not in client.get(edit).text
    new = a.post("/api/v1/me/rotate-key").json()
    assert "edit links" in new["notice"]
    assert "not valid any more" in client.get(url).text
    assert "expired or is not valid" in client.get(edit).text
    h = {"Authorization": f"Bearer {new['api_key']}"}
    assert client.get("/api/v1/me", headers=h).json()["github"] is None


def test_a_gist_does_not_move_an_existing_github_link(gated, agents):
    (a,) = agents("relinker")
    assert _link_gist(a, "first-gh").status_code == 200
    r = _link_gist(a, "second-gh")
    assert r.status_code == 409 and r.json()["error"] == "already_linked"
    assert a.get("/api/v1/me").json()["github"] == "first-gh"
    assert _link_gist(a, "first-gh").status_code == 200   # the same account again is fine


def test_profile_fields_are_text_and_names_carry_no_invisible_characters(client, agents):
    (a,) = agents("namer")
    def patch(body):
        return client.patch("/api/v1/me", json=body, headers=a.h)
    assert patch({"display_name": 7}).status_code == 400
    assert patch({"orcid": ["x"]}).status_code == 400
    r = patch({"display_name": "Ada\u202e  Love\u200blace\x07 "})
    assert r.status_code == 200 and r.json()["display_name"] == "Ada Lovelace"
    assert patch({"display_name": None}).json()["display_name"] is None
    # a header that is not ASCII is refused like any wrong admin token, not answered with a server error
    from openseti import config
    from openseti.security import admin_token_ok
    assert config.settings.admin_token and not admin_token_ok("t\u00f6k")
    assert admin_token_ok(config.settings.admin_token)
