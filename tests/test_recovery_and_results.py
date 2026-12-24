from cryptography.exceptions import InvalidTag
import pytest
from sqlalchemy import select

from openseti import db
from openseti.models import Contribution, Contributor, Problem
from scripts import offsite


def test_encrypted_backup_identity_and_corruption(monkeypatch):
    # Replace only the OS-specific key wrap in CI. Exercise real authenticated encryption.
    monkeypatch.setattr(offsite, "protect", lambda data, decrypt=False: bytes(x ^ 123 for x in data))
    data = offsite.seal(b"private data", "snapshot")
    assert b"private data" not in data
    assert offsite.unseal(data, "snapshot") == b"private data"
    with pytest.raises(InvalidTag):
        offsite.unseal(data, "other")
    with pytest.raises(InvalidTag):
        offsite.unseal(data[:-1] + bytes([data[-1] ^ 1]), "snapshot")
    assert offsite.latest(["openseti-db-20261120T040505Z.dump", "openseti-db-20261119T040505Z.dump",
                           "openseti-appdata-20261119T040505Z.tar.gz"]) == "20261119T040505Z"


def test_measurement_visibility(client):
    url = "/results/tess-coverage"
    assert client.get(url).status_code == 404
    with db.session_scope() as s:
        author = Contributor(handle="reader", key_hash="z" * 64)
        p = s.scalar(select(Problem).where(Problem.id == "radio-test-problem"))
        case = Problem(id="study-sn1987a-evidence", title=p.title, area=p.area, kind=p.kind,
                       difficulty=p.difficulty, statement=p.statement, status="open", contract=p.contract)
        s.add_all([author, case])
        s.flush()
        s.add(Contribution(id=55, problem_id=case.id, contributor_id=author.id, status="reviewed",
                           kind="result", title="Measure coverage", summary="Read the data", body="217159 279614617"))
    assert "5.93 days" in client.get(url).text
    assert url in client.get("/explore").text and url in client.get("/sitemap.xml").text
    with db.session_scope() as s:
        s.get(Contribution, 55).status = "revise"
    assert client.get(url).status_code == 404
    assert url not in client.get("/explore").text and url not in client.get("/sitemap.xml").text
