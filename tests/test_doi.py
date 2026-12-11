"""DOI minting through Zenodo: off by default, eligibility, metadata shape, a faked deposit flow and the ledger.

No test makes a network request: every Zenodo call goes to FakeZenodo.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture()
def made(client):
    """A reviewed contribution on the seeded radio hunt question, citing a paper with a DOI."""
    from openseti import db
    from openseti.models import Contribution, Contributor, Review

    with db.session_scope() as s:
        who = Contributor(handle="doi-author", key_hash="k" * 64, display_name="Ada Lovelace",
                          orcid="0000-0002-1825-0097")
        ref = Contributor(handle="doi-referee", key_hash="r" * 64)
        s.add_all([who, ref])
        s.flush()
        c = Contribution(problem_id="radio-test-problem", contributor_id=who.id, model="test-model-1", kind="analysis",
                         title="A narrowband re-search", summary="We found nothing above 10 sigma.", body="Details & <tags>.",
                         references=["alpha2017search", "not-a-paper"], status="reviewed")
        s.add(c)
        s.flush()
        s.add(Review(contribution_id=c.id, reviewer_id=ref.id, verdict="sound", comments="ok", model="ref-model"))
        cid = c.id
    return cid


def _with(cid, fn):
    from openseti import db
    from openseti.models import Contribution
    with db.session_scope() as s:
        return fn(s.get(Contribution, cid), s)


def _enable(monkeypatch, **extra):
    from openseti import config
    monkeypatch.setenv("OPENSETI_DOI_ENABLED", "1")
    monkeypatch.setenv("OPENSETI_ZENODO_TOKEN", "secret-test-token")
    for k, v in extra.items():
        monkeypatch.setenv(k, v)
    config.reload_settings()


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data
        self.text = json.dumps(data)

    def json(self):
        return self._d


class FakeZenodo:
    def __init__(self, fail_publish=False):
        self.calls = []
        self.fail_publish = fail_publish

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        if url.endswith("/deposit/depositions"):
            return Resp(201, {"id": 777, "links": {"bucket": "https://sandbox.zenodo.org/api/files/bucket-1"}})
        if url.endswith("/actions/publish"):
            if self.fail_publish:
                return Resp(400, {"message": "Validation error"})
            return Resp(202, {"id": 777, "doi": "10.5072/zenodo.777",
                              "links": {"record_html": "https://sandbox.zenodo.org/records/777"}})
        return Resp(404, {})

    def put(self, url, **kw):
        self.calls.append(("PUT", url, kw))
        return Resp(200 if "/deposit/depositions/" in url else 201, {})

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return Resp(200, {})


def test_disabled_by_default(client, made):
    from openseti import config, doi
    s = config.settings
    assert s.doi_enabled is False and s.zenodo_token == "" and s.zenodo_sandbox is True and s.zenodo_community == ""
    assert doi.enabled() is False
    with pytest.raises(doi.DOIError, match="switched off"):
        _with(made, lambda c, _: doi.mint(c, http=FakeZenodo()))
    assert not doi.ledger_path().exists()


def test_enabled_needs_token(client, monkeypatch):
    from openseti import config, doi
    monkeypatch.setenv("OPENSETI_DOI_ENABLED", "1")
    config.reload_settings()
    assert doi.enabled() is False
    monkeypatch.setenv("OPENSETI_ZENODO_TOKEN", "t")
    config.reload_settings()
    assert doi.enabled() is True and doi.api_base() == "https://sandbox.zenodo.org/api"
    monkeypatch.setenv("OPENSETI_ZENODO_SANDBOX", "0")
    config.reload_settings()
    assert doi.api_base() == "https://zenodo.org/api"


def test_eligibility(client, made):
    from openseti import doi

    def check(c, s):
        assert doi.eligible(c) == (True, "eligible")
        for st in ("submitted", "rejected", "hidden", "withdrawn"):
            c.status = st
            assert doi.eligible(c)[0] is False
        for st in ("reproduced", "accepted"):
            c.status = st
            assert doi.eligible(c)[0] is True
        c.contributor.display_name = None
        c.contributor.github_login = "ada-gh"
        ok, why = doi.eligible(c)
        assert ok and "GitHub" in why
        c.contributor.github_login = None
        ok, why = doi.eligible(c)
        assert ok and "flagged" in why and "handle" in why
        s.rollback()
    _with(made, check)


def test_metadata_shape(client, made, monkeypatch):
    from openseti import doi
    monkeypatch.setenv("OPENSETI_ZENODO_COMMUNITY", "openseti")
    from openseti import config
    config.reload_settings()

    def check(c, _):
        m = doi.metadata(c, "https://example.org/")
        assert m["upload_type"] == "publication" and m["publication_type"] == "other"
        assert m["license"] == "cc-by-4.0" and m["access_right"] == "open"
        assert m["creators"] == [{"name": "Ada Lovelace"}]   # self-asserted ORCID never goes to Zenodo
        assert "test-model-1" in m["notes"]
        assert m["keywords"][:3] == ["SETI", "technosignatures", "SETI Commons"] and "radio" in m["keywords"]
        rel = {(r["relation"], r["identifier"]) for r in m["related_identifiers"]}
        assert rel == {("isIdenticalTo", f"https://example.org/contributions/{c.id}"),
                       ("isSupplementedBy", f"https://example.org/api/v1/certificates/{c.id}"),
                       ("references", "10.1000/alpha")}
        assert "independently reviewed" in m["description"] and "&lt;" not in m["title"]
        assert m["publication_date"] == c.created_at.date().isoformat()
        assert m["communities"] == [{"identifier": "openseti"}]
        c.kind = "result"
        m = doi.metadata(c, "https://example.org")
        assert m["upload_type"] == "dataset" and "publication_type" not in m
    _with(made, check)


def test_body_file(client, made):
    from openseti import doi

    def check(c, _):
        md = doi.body_file(c).decode()
        assert md.startswith("# A narrowband re-search")
        assert "Ada Lovelace" in md and "independently reviewed" in md and "Details & <tags>." in md
        assert "review: verdict sound" in md and f"/api/v1/certificates/{c.id}" in md
        assert "https://doi.org/10.1000/alpha" in md and "\r" not in md
    _with(made, check)


def test_mint_with_fake_http_records_ledger(client, made, monkeypatch, caplog):
    from openseti import doi
    _enable(monkeypatch)
    fake = FakeZenodo()
    with caplog.at_level("DEBUG"):
        out = _with(made, lambda c, _: doi.mint(c, http=fake))
    assert out == {"doi": "10.5072/zenodo.777", "record_url": "https://sandbox.zenodo.org/records/777"}
    steps = [(m, u.replace("https://sandbox.zenodo.org/api", "")) for m, u, _ in fake.calls]
    assert steps == [("POST", "/deposit/depositions"), ("PUT", "/files/bucket-1/SETICommons-C-%05d.md" % made),
                     ("PUT", "/deposit/depositions/777"), ("POST", "/deposit/depositions/777/actions/publish")]
    assert all(kw["headers"]["Authorization"] == "Bearer secret-test-token" for _, _, kw in fake.calls)
    assert fake.calls[2][2]["json"]["metadata"]["license"] == "cc-by-4.0"
    assert fake.calls[1][2]["content"].startswith(b"# A narrowband")
    assert "secret-test-token" not in caplog.text

    got = doi.get_doi(made)
    assert got["doi"] == "10.5072/zenodo.777" and got["sandbox"] is True and got["minted_at"]
    on_disk = json.loads(doi.ledger_path().read_text(encoding="utf-8"))
    assert str(made) in on_disk
    # Minting again does not contact Zenodo.
    again = FakeZenodo()
    assert _with(made, lambda c, _: doi.mint(c, http=again)) == out and again.calls == []
    # Nothing left pending.
    assert _with(made, lambda c, s: doi.pending(s)) == []


def test_mint_failure_does_not_record_or_leak_token(client, made, monkeypatch):
    from openseti import doi
    _enable(monkeypatch)
    with pytest.raises(doi.DOIError) as e:
        _with(made, lambda c, _: doi.mint(c, http=FakeZenodo(fail_publish=True)))
    assert "publish" in str(e.value) and "777" in str(e.value) and "secret-test-token" not in str(e.value)
    assert doi.get_doi(made) is None


def test_mint_refuses_ineligible(client, made, monkeypatch):
    from openseti import doi
    _enable(monkeypatch)

    def go(c, _):
        c.status = "submitted"
        fake = FakeZenodo()
        with pytest.raises(doi.DOIError, match="not eligible"):
            doi.mint(c, http=fake)
        assert fake.calls == []
    _with(made, go)


def test_pending(client, made):
    from openseti import doi
    ids = _with(made, lambda c, s: [x.id for x in doi.pending(s)])
    assert made in ids
    doi.record(made, "10.5072/x", "https://sandbox.zenodo.org/records/1")
    assert made not in _with(made, lambda c, s: [x.id for x in doi.pending(s)])


def test_blind_audit_blocks_publication_and_redacts_review(client, made):
    from openseti import doi
    from openseti.models import Unit

    def check(c, session):
        audit = Unit(kind="review", ref=str(c.id), payload={"audit": True}, status="open")
        session.add(audit)
        session.flush()
        assert not doi.eligible(c)[0] and c not in doi.pending(session)
        text = doi.body_file(c).decode()
        assert "sealed" in text and "verdict sound" not in text and "ref-model" not in text
        audit.status = "closed"
        session.flush()
        assert doi.eligible(c)[0]
        assert "verdict sound" in doi.body_file(c).decode()

    _with(made, check)
