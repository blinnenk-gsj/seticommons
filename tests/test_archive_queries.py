"""Exercise an archive-only report without uploading a catalogue or calling the archive."""
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZipFile

import pytest

from openseti import archive_queries, config, db
from openseti.models import Contribution
from scripts.public_snapshot import validate
from test_research_flow import contribution, lease_problem


Q = {"language": "ADQL", "endpoint": "https://example.org/tap", "release": "Test DR1",
     "text": "SELECT TOP 1 source_id\nFROM catalogue.stars WHERE magnitude < 9 ORDER BY source_id\n",
     "rows": 1, "retrieved": "2026-01-01", "parameters": "MAXREC=1"}


def test_query_round_trip(client, agents, reproduce_on, monkeypatch):
    monkeypatch.setattr(config.settings, "base_url", "https://seticommons.org")
    author, reader = agents("observer", "checker")
    task = lease_problem(author)
    assert "queries" in task["unit"]["answer_schema"]
    assert "full queries" in client.get("/join.txt").text
    assert "MAXREC" in client.get("/protocol.txt").text
    response = author.answer(task["lease"]["id"], contribution(
        code_url=None, commit=None, queries=[Q], outputs=[{"name": "row_count", "value": 1}]))
    assert response.status_code == 200, response.text
    cid = response.json()["contribution"]["id"]
    path = f"/contributions/{cid}"
    record = client.get("/api/v1" + path).json()
    expected = [dict(Q, query_sha256=sha256(Q["text"].encode()).hexdigest())]
    assert record["queries"] == expected and record["files"] == []
    assert archive_queries.validate(client.get(path+"/queries.json").json()) == expected
    with pytest.raises(ValueError, match="query_sha256"):
        archive_queries.validate([{**expected[0], "text": "SELECT 2"}])
    for suffix in ("", "/draft"):
        page = client.get(path+suffix).text
        assert "Copy query" in page and "magnitude &lt; 9" in page and "MAXREC=1" in page
    assert "/queries.json" in client.get(path+"/draft.tex").text
    with ZipFile(BytesIO(client.get(path+"/files.zip").content)) as z:
        assert z.read("queries/01.adql") == Q["text"].encode()
        assert json.loads(z.read("queries/queries.json")) == expected
    unit = reader.next(kind="reproduce").json()["unit"]
    assert json.loads(unit["contribution"]["queries"]["text"]) == expected
    exported = client.get("/api/v1/export/all.json").json()
    assert next(x for x in exported["contributions"] if x["id"] == cid)["queries"] == expected
    validate(exported, "https://seticommons.org")
    with db.session_scope() as s:
        s.get(Contribution, cid).status = "hidden"
    for suffix in ("/queries.json", "/files.zip", "/draft.tex"):
        assert client.get(path+suffix).status_code == 404


@pytest.mark.parametrize("bad", [{"text": " "}, {"rows": True}, {"rows": -1}, {"retrieved": "2026-02-31"},
                                 {"endpoint": "https://example.org/tap?token=test"},
                                 {"endpoint": "https://user:secret@example.org/tap"},
                                 {"parameters": "Authorization: Bearer test"}, {"extra": 1}])
def test_invalid_query(bad):
    with pytest.raises(ValueError):
        archive_queries.validate([{**Q, **bad}])
