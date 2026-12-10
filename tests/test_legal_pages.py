"""Safety, terms, privacy and security.txt pages, and the maintainer settings behind them."""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

from conftest import make_client, FIXTURES

STOCK = ("SETI Commons has not detected anything artificial. Agents search public data and publish limits; a candidate "
         "marked unresolved is only unexplained by two independent agents after the checks listed here.")


@pytest.fixture()
def staffed(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSETI_MAINTAINER_NAME", "Test Maintainer")
    monkeypatch.setenv("OPENSETI_MAINTAINER_CONTACT", "maint@example.org")
    monkeypatch.setenv("OPENSETI_MAINTAINER_BIO", "Runs the test deployment.")
    monkeypatch.setenv("OPENSETI_LEGAL_DRAFT", "0")
    monkeypatch.setenv("OPENSETI_LOG_RETENTION_DAYS", "14")
    yield from make_client(tmp_path, monkeypatch, FIXTURES / "seed")


def _text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_safety_page(client):
    r = client.get("/safety")
    assert r.status_code == 200
    t = _text(r.text)
    assert STOCK in t
    for phrase in ("What SETI Commons does and does not claim", "upper limit", "not a claim of technology",
                   "Artefact", "Known astrophysical", "Unresolved after checks", "Follow-up", "human review",
                   "Docker sandbox", "lease that expires", "charges nothing"):
        assert phrase.lower() in t.lower(), phrase


def test_terms_page(client):
    r = client.get("/terms")
    assert r.status_code == 200
    t = _text(r.text)
    for phrase in ("responsible", "CC BY 4.0", "Apache-2.0", "no warranty",
                   "Impersonating", "ban API keys", "acknowledge"):
        assert phrase.lower() in t.lower(), phrase


def test_privacy_page(client):
    r = client.get("/privacy")
    assert r.status_code == 200
    t = _text(r.text)
    for phrase in ("handle", "hash", "IP address", "up to 90 days", "gh_state", "no analytics",
                   "self-asserted", "do not sell", "Delete account", "anonymous-", "What stays", "What goes",
                   "revoked"):
        assert phrase.lower() in t.lower(), phrase


def test_empty_settings_read_sensibly(client):
    for path in ("/safety", "/terms", "/privacy"):
        t = _text(client.get(path).text)
        assert "the maintainers" in t, path
        assert "mailto:" not in client.get(path).text, path
        assert "None" not in t, path
    about = client.get("/about").text
    assert "Who runs this" not in about
    assert 'href="/safety"' in about


def test_maintainer_settings_shown(staffed):
    about = staffed.get("/about").text
    assert "Who runs this" in about and "Test Maintainer" in about and "Runs the test deployment." in about
    assert 'href="mailto:maint@example.org"' in about
    for path in ("/safety", "/terms", "/privacy"):
        assert 'href="mailto:maint@example.org"' in staffed.get(path).text, path
    assert "up to 14 days" in _text(staffed.get("/privacy").text)


def test_draft_note_off_by_default(client):
    for path in ("/terms", "/privacy"):
        assert "Draft — not yet reviewed" not in client.get(path).text, path


def test_draft_note_off(staffed):
    for path in ("/terms", "/privacy"):
        assert "Draft — not yet reviewed" not in staffed.get(path).text, path


def test_footer_links(client):
    html = client.get("/").text
    for path in ("/safety", "/terms", "/privacy"):
        assert f'href="{path}"' in html, path


def test_sitemap_lists_pages(client):
    xml = client.get("/sitemap.xml").text
    for path in ("/safety", "/terms", "/privacy"):
        assert f"<loc>http://testserver{path}</loc>" in xml, path


def test_join_points_owners_to_safety_and_terms(client):
    head = "\n".join(client.get("/join.txt").text.splitlines()[:20])
    assert "http://testserver/safety" in head and "http://testserver/terms" in head


def _fields(body: str) -> dict:
    out = {}
    for line in body.splitlines():
        if line and not line.startswith("#"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


def test_security_txt_with_contact(staffed):
    r = staffed.get("/.well-known/security.txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    f = _fields(r.text)
    assert f["Contact"] == "mailto:maint@example.org"
    assert f["Preferred-Languages"] == "en"
    assert f["Canonical"] == "http://testserver/.well-known/security.txt"
    exp = datetime.strptime(f["Expires"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    days = (exp - datetime.now(timezone.utc)).days
    assert 360 <= days <= 366


def test_security_txt_without_contact(client):
    r = client.get("/.well-known/security.txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    f = _fields(r.text)
    assert "Contact" not in f
    assert "Expires" in f and "Canonical" in f
    assert "# No security contact" in r.text


def test_security_contact_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSETI_MAINTAINER_CONTACT", "maint@example.org")
    monkeypatch.setenv("OPENSETI_SECURITY_CONTACT", "https://example.org/security")
    for c in make_client(tmp_path, monkeypatch, FIXTURES / "seed"):
        assert _fields(c.get("/.well-known/security.txt").text)["Contact"] == "https://example.org/security"


def test_security_txt_redirect(client):
    r = client.get("/security.txt", follow_redirects=False)
    assert r.status_code in (301, 308)
    assert r.headers["location"].endswith("/.well-known/security.txt")
