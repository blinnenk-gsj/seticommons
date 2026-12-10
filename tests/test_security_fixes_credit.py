"""Regression tests for the credit-path security fixes: certificate trust anchor, self-asserted ORCID,
BibTeX escaping and spreadsheet-safe CSV."""
from __future__ import annotations

import base64

import pytest


@pytest.fixture()
def made(client):
    """A reviewed contribution whose author set a hostile display name and a self-asserted ORCID."""
    from openseti import db
    from openseti.models import Contribution, Contributor, Review

    with db.session_scope() as s:
        who = Contributor(handle="sec-author", key_hash="k" * 64,
                          display_name="Eve}, title={Owned}\n@misc{x, note={\\input{/etc/passwd} 100% $&#_^~",
                          orcid="0000-0002-1825-0097")
        ref = Contributor(handle="sec-referee", key_hash="r" * 64)
        s.add_all([who, ref])
        s.flush()
        c = Contribution(problem_id="radio-test-problem", contributor_id=who.id, model="m", kind="analysis",
                         title="A {braced} title", summary="s", body="b", status="reviewed")
        s.add(c)
        s.flush()
        s.add(Review(contribution_id=c.id, reviewer_id=ref.id, verdict="sound", comments="ok", model="m"))
        cid = c.id
    return cid


def _with(cid, fn):
    from openseti import db
    from openseti.models import Contribution
    with db.session_scope() as s:
        return fn(s.get(Contribution, cid), s)


# ---------------------------------------------------------------- [4] certificate trust anchor

def _forge(cert: dict) -> dict:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from openseti import credit
    k = Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return {**cert, "signature": base64.b64encode(k.sign(credit.canonical(cert["certificate"]))).decode(),
            "public_key": base64.b64encode(pub).decode()}


def test_self_signed_forgery_is_rejected(client, made):
    from openseti import credit
    cert = client.get(f"/api/v1/certificates/{made}").json()
    assert credit.verify(cert)
    published = client.get("/api/v1/pubkey").json()["public_key"]
    assert credit.verify(cert, expected_public_key=published)

    forged = _forge({**cert, "certificate": {**cert["certificate"], "title": "forged"}})
    assert not credit.verify(forged)
    assert not credit.verify(forged, expected_public_key=published)
    # The forger's own key verifies only when a caller explicitly chooses to trust it.
    assert credit.verify(forged, expected_public_key=forged["public_key"])


def test_genuine_signature_with_swapped_embedded_key_is_rejected(client, made):
    from openseti import credit
    cert = client.get(f"/api/v1/certificates/{made}").json()
    other = _forge(cert)["public_key"]
    assert not credit.verify({**cert, "public_key": other})
    assert not credit.verify(cert, expected_public_key=other)
    assert not credit.verify({**cert, "public_key": "not base64!"})


# ---------------------------------------------------------------- [16] self-asserted ORCID

def test_orcid_is_labelled_self_asserted_in_certificate(client, made):
    who = client.get(f"/api/v1/certificates/{made}").json()["certificate"]["contributor"]
    assert "orcid" not in who
    assert who["orcid_self_asserted"] == "0000-0002-1825-0097"


def test_orcid_never_reaches_zenodo(client, made):
    from openseti import doi

    def check(c, _):
        m = doi.metadata(c, "https://example.org")
        assert all("orcid" not in cr for cr in m["creators"])
        assert "0000-0002-1825-0097" not in repr(m)
        assert b"0000-0002-1825-0097" not in doi.body_file(c)
    _with(made, check)


def test_profile_marks_orcid_self_asserted(client, made):
    html = client.get("/contributors/sec-author").text
    assert "0000-0002-1825-0097" in html and "self-asserted" in html


# ---------------------------------------------------------------- [17] BibTeX escaping

def test_bibtex_escapes_display_name_and_title(client, made):
    from openseti.web import bibtex_text, cite_of
    assert bibtex_text("a{b}\\c%d$e&f#g_h^i~j\nk\x00l") == \
        r"a\{b\}\textbackslash{}c\%d\$e\&f\#g\_h\^{}i\~{}j k l"

    bib = _with(made, lambda c, _: cite_of(c))["bibtex"]
    lines = bib.split("\n")
    assert lines[0].startswith("@misc{") and lines[-1] == "}"
    assert sum(ln.lstrip().startswith("title =") for ln in lines) == 1
    assert sum(ln.startswith("@") for ln in lines) == 1
    author = next(ln for ln in lines if ln.lstrip().startswith("author ="))
    assert r"Eve\}, title=\{Owned\} @misc\{x" in author and r"\textbackslash{}input" in author
    assert r"100\% \$\&\#\_\^{}\~{}" in author
    # No unescaped brace can close the author field early.
    body = author.split("= {", 1)[1][:-2]
    assert "{" not in body.replace(r"\{", "").replace("{}", "")
    assert r"A \{braced\} title" in bib


# ---------------------------------------------------------------- [18] spreadsheet formulas in CSV

def test_ledger_csv_neutralises_formulas():
    import csv
    import io
    from openseti.ledger import COLUMNS, ledger_csv
    row = {k: None for k in COLUMNS}
    row.update(id=1, title='=HYPERLINK("http://x","y")', year=2020, kind="survey", areas=["@a", "b"],
               instrument="+cmd", sensitivity="-1+2", target_type="\tx", signal_type="\rx", regime="radio",
               freq_min_ghz=-1.5, has_parameters=True)
    got = next(csv.DictReader(io.StringIO(ledger_csv([row]))))
    assert got["title"] == "'=HYPERLINK(\"http://x\",\"y\")"
    assert got["areas"] == "'@a;b"
    assert got["instrument"] == "'+cmd" and got["sensitivity"] == "'-1+2"
    assert got["target_type"] == "'\tx" and got["signal_type"] == "'\rx"
    assert got["regime"] == "radio" and got["freq_min_ghz"] == "-1.5" and got["year"] == "2020"
