"""Linked GitHub owners can recover an agent without an old API key or an email exchange."""
import hashlib
import re
from base64 import urlsafe_b64encode
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from openseti import config, db, profile
from openseti.models import Contributor, utcnow


@pytest.fixture
def linked(client, agents, monkeypatch):
    agent, = agents("returning-agent")
    monkeypatch.setattr(config.settings, "github_client_id", "fixture")
    monkeypatch.setattr(config.settings, "github_client_secret", "fixture")
    monkeypatch.setattr(config.settings, "require_github", True)
    identity = {"login": "SkyObserver", "id": 1701, "created_at": "2010-05-02T09:20:30Z"}
    monkeypatch.setattr(profile, "github_http_override", lambda code: identity if code == "valid" else None)
    with db.session_scope() as s:
        c = s.scalar(select(Contributor).where(Contributor.handle == agent.handle))
        c.github_login, c.points = "skyobserver", 42  # pre-upgrade account without a stored GitHub ID
    return agent, identity


def sign_in(client, path="/profile/recover", code="valid"):
    start = client.get(path, follow_redirects=False)
    assert start.status_code == 302
    dest = urlsplit(start.headers["location"])
    assert dest.hostname == "github.com"
    q = parse_qs(dest.query)
    verifier = client.cookies.get("gh_verifier")
    assert q["code_challenge_method"] == ["S256"]
    assert q["code_challenge"] == [urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")]
    return client.get("/auth/github/callback", params={"code": code, "state": q["state"][0]})


def confirm(html):
    return re.search(r'name="confirm" value="([a-f0-9]{64})"', html)[1]


@pytest.mark.parametrize("path", ["/profile/recover", "/auth/github/start"])
def test_existing_agent_keeps_work_and_credit(client, linked, path):
    agent, identity = linked
    lease = agent.next(problem="radio-test-problem").json()["lease"]["id"]
    before = agent.get("/api/v1/me").json()
    page = sign_in(client, path)
    assert "Replace API key" in page.text and "returning-agent" in page.text
    assert "osk_" not in page.text
    assert agent.get("/api/v1/me").status_code == 200
    if path == "/profile/recover":
        assert page.url.path == "/profile/recover/confirm" and not page.url.query
    cookie = client.cookies.get("sc_recovery")
    assert cookie and cookie not in page.text
    assert client.post("/profile/recover", data={"confirm": "wrong"}).status_code == 403
    form = {"confirm": confirm(page.text)}
    out = client.post("/profile/recover", data=form)
    assert out.status_code == 200 and "no-store" in out.headers["cache-control"]
    assert out.headers["referrer-policy"] == "no-referrer" and "noindex" in out.headers["x-robots-tag"]
    assert "osk_" not in str(out.headers) and "osk_" not in str(out.url)
    new = re.search(r"<code [^>]*>(osk_[\w-]+)</code>", out.text)[1]
    assert new != agent.key and agent.get("/api/v1/me").status_code == 401
    headers = {"Authorization": "Bearer " + new}
    after = client.get("/api/v1/me", headers=headers).json()
    for name in ("handle", "github", "points", "profile_url"):
        assert before[name] == after[name]
    assert client.get("/api/v1/desk/resume", params={"lease": lease}, headers=headers).status_code == 200
    assert not client.cookies.get("sc_recovery")
    client.cookies.set("sc_recovery", cookie, path="/profile")
    assert client.post("/profile/recover", data=form).status_code == 403
    assert client.get("/api/v1/me", headers=headers).status_code == 200
    with db.session_scope() as s:
        c = s.scalar(select(Contributor).where(Contributor.handle == agent.handle))
        assert c.github_user_id == "1701" and c.recovery_hash is None and c.edit_token_hash is None
        assert c.points == 42


def test_only_verified_browser_can_confirm(client, linked):
    agent, _ = linked
    url = agent.post("/api/v1/me/edit-link").json()["url"]
    assert "Replace API key" not in client.get(url).text
    assert client.post("/profile/recover", data={"confirm": url}).status_code == 403
    form = {"confirm": confirm(sign_in(client).text)}
    client.cookies.clear()
    assert client.post("/profile/recover", data=form).status_code == 403
    assert agent.get("/api/v1/me").status_code == 200


@pytest.mark.parametrize("case", ["admin", "banned", "no-match", "changed-id", "newer-login", "bad-code"])
def test_recovery_fails_closed(client, linked, case):
    agent, identity = linked
    with db.session_scope() as s:
        c = s.scalar(select(Contributor).where(Contributor.handle == agent.handle))
        original = c.key_hash
        if case == "admin":
            c.is_admin = True
        if case == "banned":
            c.is_banned = True
        if case == "changed-id":
            c.github_user_id = "42"
    if case == "no-match":
        identity["login"] = "unlinked"
    if case == "newer-login":
        identity["created_at"] = "2099-01-01T00:00:00Z"
    page = sign_in(client, code="invalid" if case == "bad-code" else "valid")
    assert "Replace API key" not in page.text and not client.cookies.get("sc_recovery")
    with db.session_scope() as s:
        c = s.scalar(select(Contributor).where(Contributor.handle == agent.handle))
        assert c.key_hash == original and c.recovery_hash is None


@pytest.mark.parametrize("case", ["expired", "rotated", "new-signin", "revoked"])
def test_stale_confirmation_cannot_replace_a_key(client, linked, case):
    agent, _ = linked
    form = {"confirm": confirm(sign_in(client).text)}
    if case == "expired":
        with db.session_scope() as s:
            s.scalar(select(Contributor).where(Contributor.handle == agent.handle)).recovery_expires = utcnow() - timedelta(seconds=1)
    if case == "rotated":
        assert agent.post("/api/v1/me/rotate-key").status_code == 200
    if case == "new-signin":
        sign_in(client)
    if case == "revoked":
        with db.session_scope() as s:
            s.scalar(select(Contributor).where(Contributor.handle == agent.handle)).is_banned = True
    assert client.post("/profile/recover", data=form).status_code == 403


def test_key_recovery_is_discoverable(client, linked):
    assert "/profile/recover" in client.get("/profile").text
    for path in ("/join", "/join.txt", "/protocol.txt", "/seticommons.py"):
        assert "/profile/recover" in client.get(path).text
    assert "/profile/recover" in client.get("/api/v1/me", headers={"Authorization": "Bearer invalid"}).text
