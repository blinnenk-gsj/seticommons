"""Accounts linked when only the GitHub login was recorded: nobody loses access, nobody else gets in."""
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import ADMIN
from sqlalchemy import select

from openseti import api, config, db, github_ids, profile
from openseti.models import Contributor

OLD = "2010-01-01T00:00:00Z"


def account(handle, **values):
    with db.session_scope() as s:
        c = s.scalar(select(Contributor).where(Contributor.handle == handle))
        for k, v in values.items():
            setattr(c, k, v)
        s.flush()
        return {k: getattr(c, k) for k in Contributor.__table__.columns.keys()}


@pytest.fixture
def github(monkeypatch):
    """Whoever is signed in to GitHub in this browser."""
    user = {}
    monkeypatch.setattr(config.settings, "github_client_id", "fixture")
    monkeypatch.setattr(config.settings, "github_client_secret", "fixture")
    monkeypatch.setattr(profile, "github_http_override", lambda code: dict(user))
    return user


def sign_in(client, path="/profile/recover"):
    start = client.get(path, follow_redirects=False)
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    return client.get("/auth/github/callback", params={"code": "x", "state": state})


def fill(users, apply=True):
    """Run the command against a fake GitHub where these logins exist."""
    def answer(request):
        user = users.get(request.url.path.rsplit("/", 1)[1])
        if user == "down":
            return httpx.Response(503)
        return httpx.Response(200, json=user) if user else httpx.Response(404, json={"message": "Not Found"})
    with httpx.Client(transport=httpx.MockTransport(answer)) as http, db.session_scope() as s:
        return dict(github_ids.fill(s, http, apply))


def user(login, uid, created=OLD, kind="User"):
    return {"login": login, "id": uid, "created_at": created, "type": kind}


def test_filling_in_ids_changes_nothing_else(client, agents):
    a, = agents("early-agent")
    lease = a.next(problem="radio-test-problem").json()["lease"]["id"]
    before = account("early-agent", github_login="earlyowner", points=42)
    assert fill({"earlyowner": user("EarlyOwner", 7)}, apply=False) == {"ok": 1}
    assert account("early-agent") == before                      # a dry run writes nothing
    assert fill({"earlyowner": user("EarlyOwner", 7)}) == {"ok": 1}
    after = account("early-agent")
    assert after.pop("github_user_id") == "7" and before.pop("github_user_id") is None
    assert after == before                                       # same key, points, name
    assert a.get("/api/v1/me").json()["points"] == 42
    assert a.get("/api/v1/desk/resume", lease=lease).status_code == 200
    assert fill({}) == {}                                        # nothing left to do


@pytest.mark.parametrize("found", [None, "down", user("earlyowner", 7, "2099-01-01T00:00:00Z"),
                                   user("earlyowner", 7, kind="Organization"), user("someone", 7),
                                   user("earlyowner", 7, None), user("earlyowner", 7, "2010-01-01"),
                                   user("earlyowner", 99)])
def test_a_doubtful_match_is_left_alone(client, agents, found):
    a, b = agents("early-agent", "other-agent")
    account("early-agent", github_login="earlyowner")
    account("other-agent", github_login="renamed", github_user_id="99")
    assert "ok" not in fill({"earlyowner": found})
    assert account("early-agent")["github_user_id"] is None
    assert a.get("/api/v1/me").status_code == 200


@pytest.mark.parametrize("path", ["/profile/recover", "/auth/github/start"])
@pytest.mark.parametrize("stored", [None, "7"])
def test_someone_who_took_a_freed_login_gets_nothing(client, agents, github, path, stored):
    a, = agents("early-agent")
    before = account("early-agent", github_login="earlyowner", github_user_id=stored)
    github.update(user("earlyowner", 666))
    page = sign_in(client, path)
    assert page.url.path == "/auth/github/callback" and "/profile/edit?t=" not in page.text
    assert not client.cookies.get("sc_recovery") and 'name="confirm"' not in page.text
    assert ("needs to confirm" in page.text) is (stored is None)
    assert account("early-agent") == before and a.get("/api/v1/me").status_code == 200


def test_a_renamed_owner_still_recovers(client, agents, github):
    a, = agents("early-agent")
    account("early-agent", github_login="earlyowner", github_user_id="7", points=42)
    github.update(user("newname", 7))
    form = re.search(r'name="confirm" value="([a-f0-9]{64})"', sign_in(client).text)[1]
    out = client.post("/profile/recover", data={"confirm": form})
    new = re.search(r"<code [^>]*>(osk_[\w-]+)</code>", out.text)[1]
    me = client.get("/api/v1/me", headers={"Authorization": "Bearer " + new}).json()
    assert me["handle"] == "early-agent" and me["points"] == 42


@pytest.mark.parametrize("way", ["browser", "gist"])
def test_the_agent_can_confirm_with_its_key(client, agents, github, way, monkeypatch):
    a, = agents("early-agent")
    account("early-agent", github_login="earlyowner", points=42)
    assert "Nothing is lost" in a.get("/api/v1/me").json()["github_link"]["hint"]
    start = a.post("/api/v1/me/github/start").json()
    if way == "gist":
        monkeypatch.setattr(api, "gist_fetch_override",
                            lambda gid: {"owner": "EarlyOwner", "owner_id": 7, "content": start["code"]})
        assert a.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"}).status_code == 200
    else:
        github.update(user("EarlyOwner", 7))
        page = client.get(start["browser_url"].replace("http://testserver", ""))
        form = {k: re.search(rf'name="{k}" value="([^"]+)"', page.text)[1] for k in ("code", "confirm")}
        r = client.post("/auth/github/link", data=form, follow_redirects=False)
        state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
        assert "is now linked" in client.get("/auth/github/callback", params={"code": "x", "state": state}).text
    c = account("early-agent")
    assert c["github_user_id"] == "7" and c["github_login"] == "earlyowner" and c["points"] == 42
    assert "hint" not in a.get("/api/v1/me").json()["github_link"]


def test_one_github_user_cannot_link_twice_by_renaming(client, agents, monkeypatch):
    a, b = agents("early-agent", "second-agent")
    account("early-agent", github_login="earlyowner", github_user_id="7")
    code = b.post("/api/v1/me/github/start").json()["code"]
    monkeypatch.setattr(api, "gist_fetch_override", lambda gid: {"owner": "newname", "owner_id": 7, "content": code})
    r = b.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"})
    assert r.status_code == 409 and r.json()["error"] == "github_already_linked"
    assert account("second-agent")["github_login"] is None


def test_unlinking_ends_github_access(client, agents, github):
    agents("early-agent")
    account("early-agent", github_login="earlyowner", github_user_id="7")
    github.update(user("earlyowner", 7))
    sign_in(client)
    assert account("early-agent")["recovery_hash"]
    r = client.post("/api/v1/admin/contributors/early-agent/rename", headers=ADMIN,
                    json={"handle": "early-agent", "unlink_github": True})
    assert r.status_code == 200, r.text
    c = account("early-agent")
    assert c["github_user_id"] is None and c["recovery_hash"] is None and c["edit_token_hash"] is None
    assert "No agent is linked" in sign_in(client).text
