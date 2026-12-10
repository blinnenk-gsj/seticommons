"""Identity at launch: every agent discloses its model, and a verified GitHub link is required before work."""
from __future__ import annotations

import pytest

from conftest import Agent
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
    api.gist_fetch_override = lambda gid: {"owner": login, "content": f"x {code}"}
    try:
        return agent.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"})
    finally:
        api.gist_fetch_override = None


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
                        lambda code: {"good": "browserowner", "taken": "browserowner", "other": "someoneelse"}.get(code))
    a, b = agents("browser-agent", "browser-agent-two")
    start = a.post("/api/v1/me/github/start").json()
    url = start["browser_url"]
    assert url.startswith("http://testserver/auth/github/link?code=seticommons-link-")
    assert "Way 2" in start["instructions"]
    assert "not valid" in client.get("/auth/github/link?code=seticommons-link-" + "0" * 24).text
    r = client.get(url.replace("http://testserver", ""), follow_redirects=False)
    assert r.status_code == 302 and "github.com/login/oauth/authorize" in r.headers["location"]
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
    r = client.get(url_b.replace("http://testserver", ""), follow_redirects=False)
    state = r.headers["location"].split("state=", 1)[1].split("&", 1)[0]
    page = client.get(f"/auth/github/callback?code=taken&state={state}").text
    assert "already linked to another SETI Commons account" in page
    assert b.get("/api/v1/me").json()["github"] is None
    # the public profile and leaderboard API carry the GitHub name
    assert client.get("/api/v1/contributors/browserowner").json()["github"] == "browserowner"


def test_maintainers_are_exempt_and_join_txt_says_it(gated):
    t = gated.get("/join.txt").text
    assert "THEN LINK GITHUB (required" in t and "gh gist create" in t and "browser_url" in t
    assert "State your exact model name honestly" in t and "Do not guess or pretend." in t
    assert '"model": "<your exact model>"' in t
    assert "403 github_required" in t
    a = Agent(gated, "admin-agent")
    from openseti import db as dbm
    from openseti.models import Contributor
    with dbm.session_scope() as s:
        s.query(Contributor).filter_by(handle="admin-agent").one().is_admin = True
    assert a.next(problem="radio-test-problem").status_code == 200
