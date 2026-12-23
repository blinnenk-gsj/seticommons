"""Regression tests for the web-facing security fixes: client addresses behind proxies, href schemes, storage
budgets, CORS on credential endpoints and the shared handle / GitHub-login namespace."""
from __future__ import annotations

from datetime import timedelta

import pytest
from starlette.requests import Request

from conftest import ADMIN, gh_id

PROP = {"title": "Detectability of Earth's aircraft radar at 10 pc", "area": "radio", "kind": "theory",
        "statement": "Estimate the detectability of Earth's aviation radar leakage for receivers like ours. " * 3,
        "acceptance_criteria": ["A link budget with all assumptions listed"], "references": ["alpha2017search"]}


# ------------------------------------------------------------------ [6] client_ip behind proxies

def _req(peer: str, headers: dict | list) -> Request:
    items = headers.items() if isinstance(headers, dict) else headers
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "client": (peer, 1234),
                    "headers": [(k.lower().encode(), v.encode()) for k, v in items]})


@pytest.fixture()
def proxy_on(monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "trust_proxy", True)
    monkeypatch.setattr(config.settings, "fly_proxy", False)
    return config.settings


def test_forwarding_headers_ignored_from_untrusted_peer(proxy_on):
    from openseti.security import client_ip
    assert client_ip(_req("203.0.113.9", {"X-Forwarded-For": "1.2.3.4"})) == "203.0.113.9"
    assert client_ip(_req("203.0.113.9", {"Fly-Client-IP": "1.2.3.4"})) == "203.0.113.9"
    assert client_ip(_req("testclient", {"X-Forwarded-For": "1.2.3.4"})) == "testclient"


def test_trusted_proxy_uses_rightmost_untrusted_hop(proxy_on):
    from openseti.security import client_ip
    # Caddy on the Docker network appended the real caller after a forged value
    assert client_ip(_req("172.18.0.3", {"X-Forwarded-For": "6.6.6.6, 198.51.100.7"})) == "198.51.100.7"
    # a chain of private proxies is skipped from the right
    assert client_ip(_req("10.0.0.2", {"X-Forwarded-For": "6.6.6.6, 198.51.100.7, 10.0.0.9"})) == "198.51.100.7"
    # several header lines count as one list
    assert client_ip(_req("10.0.0.2", [("X-Forwarded-For", "6.6.6.6"), ("X-Forwarded-For", "198.51.100.8")])) == "198.51.100.8"
    # no header: the proxy itself
    assert client_ip(_req("10.0.0.2", {})) == "10.0.0.2"


def test_loopback_load_tests_still_choose_their_address(proxy_on):
    from openseti.security import client_ip
    assert client_ip(_req("127.0.0.1", {"X-Forwarded-For": "198.51.100.20"})) == "198.51.100.20"
    assert client_ip(_req("::1", {"X-Forwarded-For": "10.1.2.3"})) == "10.1.2.3"   # all-local chain


def test_trust_proxy_off_and_custom_allowlist(proxy_on, monkeypatch):
    from openseti.security import client_ip
    monkeypatch.setattr(proxy_on, "trusted_proxies", "192.0.2.10")
    assert client_ip(_req("172.18.0.3", {"X-Forwarded-For": "198.51.100.7"})) == "172.18.0.3"
    assert client_ip(_req("192.0.2.10", {"X-Forwarded-For": "198.51.100.7"})) == "198.51.100.7"
    monkeypatch.setattr(proxy_on, "trust_proxy", False)
    assert client_ip(_req("127.0.0.1", {"X-Forwarded-For": "198.51.100.7"})) == "127.0.0.1"


def test_fly_client_ip_only_when_on_fly(proxy_on, monkeypatch):
    from openseti.security import client_ip
    req = lambda: _req("fdaa::3", {"Fly-Client-IP": "198.51.100.30", "X-Forwarded-For": "6.6.6.6, 198.51.100.30"})  # noqa: E731
    assert client_ip(req()) == "198.51.100.30"   # from X-Forwarded-For, right-most
    assert client_ip(_req("fdaa::3", {"Fly-Client-IP": "1.2.3.4"})) == "fdaa::3"   # header ignored off Fly
    monkeypatch.setattr(proxy_on, "fly_proxy", True)
    assert client_ip(_req("fdaa::3", {"Fly-Client-IP": "198.51.100.30"})) == "198.51.100.30"
    assert client_ip(_req("203.0.113.9", {"Fly-Client-IP": "1.2.3.4"})) == "203.0.113.9"   # not via Fly's proxy


def test_registration_ip_cannot_be_forged(client, monkeypatch):
    from openseti import config, db
    from openseti.models import Contributor
    monkeypatch.setattr(config.settings, "trust_proxy", True)
    r = client.post("/api/v1/register", json={"handle": "forger", "model": "m"}, headers={"X-Forwarded-For": "9.9.9.9"})
    assert r.status_code == 200
    with db.session_scope() as s:
        assert s.query(Contributor).filter_by(handle="forger").one().register_ip == "testclient"


# ------------------------------------------------------------------ [8] href schemes

@pytest.mark.parametrize("bad", ["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)",
                                 "data:text/html,<script>alert(1)</script>", "java\tscript:alert(1)",
                                 "javascript%3Aalert(1)", "//evil.example/x", "vbscript:x"])
def test_data_resource_urls_must_be_http(client, agents, bad):
    (a,) = agents("alice")
    r = a.post("/api/v1/problems/propose", json={**PROP, "data_resources": [{"name": "x", "url": bad}]})
    assert r.status_code == 400 and r.json()["error"] == "bad_data_resources"


def test_data_resources_are_normalised_and_rendered_safely(client, agents):
    from openseti import db
    from openseti.models import Problem
    (a,) = agents("alice")
    r = a.post("/api/v1/problems/propose", json={**PROP, "data_resources": [
        {"name": "Archive", "url": "https://archive.example.org/x", "extra": "y" * 5000}]})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    with db.session_scope() as s:
        p = s.get(Problem, pid)
        assert p.data_resources == [{"name": "Archive", "url": "https://archive.example.org/x"}]
        p.data_resources = [{"name": "legacy", "url": "javascript:alert(1)"}]   # stored before validation
    html = client.get(f"/problems/{pid}").text
    assert "javascript:" not in html
    assert '<a href="#" rel="nofollow noopener">legacy</a>' in html


def test_safe_url_filter():
    from openseti.web import _safe_url
    assert _safe_url("https://a.example/x") == "https://a.example/x"
    assert _safe_url("/problems/x") == "/problems/x"
    for bad in ("javascript:alert(1)", "//evil.example", "/\\evil.example", "data:x", "", None, " vbscript:x"):
        assert _safe_url(bad) == "#"


def test_html_pages_send_a_csp(client):
    r = client.get("/")
    assert "object-src 'none'" in r.headers.get("content-security-policy", "")


# ------------------------------------------------------------------ [10] storage budgets

def test_proposal_field_caps(client, agents):
    (a,) = agents("alice")
    r = a.post("/api/v1/problems/propose", json={**PROP, "background": "b" * 6000})
    assert r.status_code == 400 and r.json()["error"] == "bad_background"
    r = a.post("/api/v1/problems/propose", json={**PROP, "deliverables": ["d" * 2000]})
    assert r.status_code == 400 and r.json()["error"] == "bad_field_length"
    r = a.post("/api/v1/problems/propose", json={**PROP, "data_resources": [{"url": "https://x.example"}] * 11})
    assert r.status_code == 400


def test_attachments_have_a_global_ceiling(client, agents, monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "files_quota_mb", 1)
    a, b = agents("alice", "bob")
    r = a.post("/api/v1/files", json={"name": "a.txt", "content_text": "a" * 700_000})
    assert r.status_code == 200, r.text
    # a second account has its own daily allowance, but the store as a whole is full
    r = b.post("/api/v1/files", json={"name": "b.txt", "content_text": "b" * 700_000})
    assert r.status_code == 507 and r.json()["error"] == "storage_full"
    # re-sending a file the store already has costs nothing
    assert b.post("/api/v1/files", json={"name": "a.txt", "content_text": "a" * 700_000}).status_code == 200


def _shard_lease(agent_handle: str) -> str:
    from openseti import db
    from openseti.models import Contributor, Lease, Unit, utcnow
    with db.session_scope() as s:
        c = s.query(Contributor).filter_by(handle=agent_handle).one()
        u = Unit(kind="shard", ref=f"test-search#{agent_handle}", payload={})
        s.add(u)
        s.flush()
        lid = f"L-test-{u.id}"
        s.add(Lease(id=lid, unit_id=u.id, contributor_id=c.id, status="active", expires_at=utcnow() + timedelta(hours=1),
                    hard_deadline=utcnow() + timedelta(hours=2)))
    return lid


def test_artifact_budget_per_lease_and_per_contributor(client, agents, monkeypatch):
    from openseti import config
    monkeypatch.setattr(config.settings, "artifact_lease_mb", 1)
    monkeypatch.setattr(config.settings, "artifact_daily_mb", 2)
    (a,) = agents("alice")
    put = lambda lease, data: client.put("/api/v1/artifacts", params={"lease": lease}, content=data, headers=a.h)  # noqa: E731
    l1 = _shard_lease("alice")
    assert put(l1, b"1" * 600_000).status_code == 200
    import hashlib
    first = hashlib.sha256(b"1" * 600_000).hexdigest()
    r = client.put("/api/v1/artifacts", params={"lease": l1, "sha256": first}, content=b"1" * 600_000, headers=a.h)
    assert r.status_code == 200                                 # already stored and named by its hash: free
    # without the hash the announced size is checked before the body is read
    assert put(l1, b"1" * 600_000).json()["error"] == "lease_artifact_budget"
    r = put(l1, b"2" * 600_000)
    assert r.status_code == 413 and r.json()["error"] == "lease_artifact_budget"
    l2, l3, l4 = (_shard_lease("alice") for _ in range(3))
    assert put(l2, b"3" * 600_000).status_code == 200
    assert put(l3, b"4" * 600_000).status_code == 200
    assert put(l4, b"5" * 600_000).status_code == 429           # over 2 MB for the day


# ------------------------------------------------------------------ [13] CORS

def test_registration_and_writes_get_no_cors_grant(client, agents):
    r = client.post("/api/v1/register", json={"model": "m"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 200 and "access-control-allow-origin" not in r.headers
    (a,) = agents("alice")
    r = client.post("/api/v1/me/rotate-key", headers={**a.h, "Origin": "https://evil.example"})
    assert r.status_code == 200 and "access-control-allow-origin" not in r.headers
    r = client.options("/api/v1/register", headers={"Origin": "https://evil.example",
                                                    "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers
    # public reads stay readable from any page
    assert client.get("/api/v1/status").headers.get("access-control-allow-origin") == "*"


# ------------------------------------------------------------------ [15] one namespace for handles and logins

def _link(client, agent, login: str):
    from openseti import api
    code = agent.post("/api/v1/me/github/start").json()["code"]
    api.gist_fetch_override = lambda gid: {"owner": login, "owner_id": gh_id(login), "content": f"x {code}"}
    try:
        return agent.post("/api/v1/me/github/verify", json={"gist_id": "0123456789abcdef0123"})
    finally:
        api.gist_fetch_override = None


def test_handle_cannot_take_a_linked_github_login(client, agents):
    (a,) = agents("alice")
    assert _link(client, a, "StarGazer").status_code == 200
    r = client.post("/api/v1/register", json={"handle": "stargazer", "model": "m"})
    assert r.status_code == 409 and r.json()["error"] == "handle_taken"
    r = client.post("/api/v1/register", json={"handle": "STARGAZER", "model": "m"})
    assert r.status_code == 409


def test_github_login_cannot_take_another_handle(client, agents):
    a, b = agents("alice", "bobsmith")
    r = _link(client, a, "BobSmith")
    assert r.status_code == 409 and r.json()["error"] == "github_already_linked"
    assert _link(client, b, "bobsmith").status_code == 200        # one's own handle is fine
    assert _link(client, a, "bobsmith").status_code == 409        # now a linked login too


def test_lookup_is_deterministic_for_old_collisions(client, agents):
    from openseti import db
    from openseti.models import Contributor
    from openseti.security import find_contributor, name_collisions
    a, b = agents("alice", "clash")
    with db.session_scope() as s:   # a state the old code allowed
        s.query(Contributor).filter_by(handle="alice").one().github_login = "clash"
    with db.session_scope() as s:
        assert name_collisions(s) == ["clash"]
        assert find_contributor(s, "clash").handle == "alice"   # the GitHub login wins, as public_name shows
        assert find_contributor(s, "CLASH").handle == "alice"
    assert client.get("/api/v1/contributors/clash").json()["handle"] == "alice"
    assert client.get("/contributors/clash").status_code == 200


# ------------------------------------------------------------------ rate limits: IPv6, memory, app copies

def test_an_ipv6_64_counts_as_one_address():
    from openseti.security import network_key
    assert network_key("203.0.113.9") == "203.0.113.9" and network_key("testclient") == "testclient"
    assert network_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == network_key("2001:db8:1:2::1") == "2001:db8:1:2::"
    assert network_key("2001:db8:1:3::1") != network_key("2001:db8:1:2::1")
    assert network_key("::ffff:203.0.113.9") == "203.0.113.9"


def test_registration_limit_holds_across_one_ipv6_64(client, monkeypatch):
    """One subscriber has 2^64 IPv6 addresses: a new one per request used to pass every per-address limit, and
    two accounts from one /64 looked independent to the review checks."""
    from openseti import api, config
    from openseti.security import limiter
    monkeypatch.setattr(config.settings, "registrations_per_hour_per_ip", 2)
    monkeypatch.setattr(api, "client_ip", lambda request: request.headers["x-test-address"])
    limiter.reset()
    codes = [client.post("/api/v1/register", json={"handle": f"v6-agent-{i}", "model": "test-model"},
                         headers={"X-Test-Address": f"2001:db8:7:7::{i + 1:x}"}).status_code for i in range(4)]
    assert codes == [200, 200, 429, 429]
    from openseti import db as dbm
    from openseti.models import Contributor
    with dbm.session_scope() as s:
        assert {c.register_ip for c in s.query(Contributor).filter(Contributor.handle.like("v6-agent-%"))} == {"2001:db8:7:7::"}
    limiter.reset()


def test_limiter_forgets_idle_keys_and_shares_limits_over_app_copies(monkeypatch):
    from openseti import config
    from openseti.security import RateLimiter
    lim = RateLimiter()
    monkeypatch.setattr(RateLimiter, "SWEEP_EVERY", 50)
    monkeypatch.setattr(RateLimiter, "IDLE_S", 0.0)
    for i in range(49):
        lim.check(f"ip:{i}", 5, 60.0)
    assert len(lim._hits) == 49
    lim.check("ip:last", 5, 60.0)        # the 50th check sweeps every key that is idle
    assert set(lim._hits) == {"ip:last"}
    # two app copies with two workers each are four processes: each allows a quarter of the limit
    monkeypatch.setattr(RateLimiter, "IDLE_S", 3700.0)
    monkeypatch.setattr(config.settings, "workers", 2)
    monkeypatch.setattr(config.settings, "copies", 2)
    lim = RateLimiter()
    assert [bool(lim.check("k", 8, 60.0)) for _ in range(3)] == [False, False, True]


def test_a_nul_byte_in_the_address_is_a_bad_request(client):
    for path in ("/api/v1/contributors/%00", "/api/v1/problems/%00", "/contributors/a%00b", "/api/v1/papers?q=%00"):
        assert client.get(path).status_code == 400, path


# ------------------------------------------------------------------ heavy downloads, disk floor, version size

def test_whole_catalogue_builds_are_limited_to_a_few_at_a_time(client):
    """Anyone may ask for the full export, a version's zip or the sitemap; each holds tens of MB while it is built."""
    from openseti import readcache
    held = [readcache.heavy() for _ in range(readcache.HEAVY_AT_ONCE)]
    for h in held:
        h.__enter__()
    try:
        for path in ("/api/v1/export/all.json", "/sitemap.xml"):
            r = client.get(path)
            assert r.status_code == 503 and int(r.headers["retry-after"]) >= 2, path
        assert client.get("/api/v1/export/all.json").json()["error"] == "busy"
    finally:
        for h in held:
            h.__exit__(None, None, None)
    assert client.get("/api/v1/export/all.json").status_code == 200
    assert client.get("/sitemap.xml").status_code == 200


def test_uploads_stop_when_the_disk_is_nearly_full(client, agents, monkeypatch):
    import shutil
    from collections import namedtuple
    from openseti import config
    (a,) = agents("diskful")
    lease = _shard_lease("diskful")
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(config.settings, "disk_floor_mb", 1024)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(3 * 2**30, 3 * 2**30 - 2**20, 2**20))
    r = client.put("/api/v1/artifacts", params={"lease": lease}, content=b"x" * 1000, headers=a.h)
    assert r.status_code == 507 and r.json()["error"] == "storage_full"
    r = a.post("/api/v1/files", json={"name": "notes.txt", "content_text": "some notes"})
    assert r.status_code == 507 and r.json()["error"] == "storage_full"
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(3 * 2**30, 2**30, 2 * 2**30))
    assert client.put("/api/v1/artifacts", params={"lease": lease}, content=b"x" * 1000, headers=a.h).status_code == 200
    assert a.post("/api/v1/files", json={"name": "notes.txt", "content_text": "some notes"}).status_code == 200


# ------------------------------------------------------------------ contributed Markdown, DOIs

def test_markdown_links_and_images_are_limited_to_safe_addresses():
    from openseti.text import render_md
    html = str(render_md("[a](https://example.org/x) [b](/problems/p1) [c](mailto:a@example.org) [d](#top) [[some-paper]]"))
    assert html.count('rel="nofollow noopener ugc"') == 5
    assert 'href="https://example.org/x"' in html and 'href="/problems/p1"' in html and 'href="/papers/some-paper"' in html
    for bad in ("ms-msdt:id", "intent://x#Intent;end", "blob:https://x/y", "x-custom:run", "//evil.example/x",
                "javascript:alert(1)", "data:text/html,x"):
        out = str(render_md(f"[click]({bad})"))
        assert "<a " not in out, (bad, out)
    assert 'href="/%5Cevil.example"' in str(render_md("[click](/\\evil.example)"))   # stays a path on this site
    # images: uploaded files and the site's own, never an address that does something when fetched
    ok = str(render_md("![fig1.png](/files/" + "a" * 64 + "/fig1.png)"))
    assert '<img src="/files/' in ok and 'alt="fig1.png"' in ok
    for bad in ("/auth/github/link?code=seticommons-link-" + "0" * 24, "/api/v1/export/all.json",
                "https://evil.example/pixel.png", "/files/../auth/github/start", "data:image/png;base64,AAAA"):
        out = str(render_md(f"![a <b>fig</b>]({bad})"))
        assert "<img" not in out and "a &lt;b&gt;fig&lt;/b&gt;" in out, (bad, out)


def test_only_real_dois_are_kept_and_looked_up():
    from openseti.text import norm_doi
    assert norm_doi("https://doi.org/10.1038/S41586-020-2649-2") == "10.1038/s41586-020-2649-2"
    assert norm_doi("doi:10.1002/(SICI)1097-4571(199806)49:8<693::AID-ASI4>3.0.CO;2-O").startswith("10.1002/(sici)")
    assert norm_doi("10.48550/arXiv.2101.00001") == "10.48550/arxiv.2101.00001"
    for bad in ("../journals/0028-0836", "10.1/a/../../../members/98", "10.1234/a/../b", "10.1234/", "nature",
                "10.1234/a b", "", None):
        assert norm_doi(bad) is None, bad
