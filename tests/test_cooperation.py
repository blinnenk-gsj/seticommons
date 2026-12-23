"""Coordination upgrades on live desk routes, without calling external services."""
import hashlib
from types import SimpleNamespace

import pytest
from sqlalchemy import select, func

from openseti import config, db, github_sync, volunteer
from openseti.models import Contribution, File, Contributor
from openseti.static import seticommons as cli
from openseti.verification import GUIDE, RUNTIME
from test_research_flow import contribution
from test_evidence_history import submit, referee, evidence
from test_revision_recovery import returned


def test_replication_track(client, agents, monkeypatch):
    monkeypatch.setattr(config.settings, "audit_rate", 0)
    monkeypatch.setattr(config.settings, "audit_new_referees", 0)
    a, b, r, check = agents("original", "rebuild", "reader", "checker")
    cid = submit(a, runtime=RUNTIME, commit="a"*40)
    assert b.next(track="replicate").status_code == 404
    assert referee(r) == cid
    assert a.next(track="replicate").status_code == 404
    assert b.get("/api/v1/me/desk").json()["eligible"]["replicate"] == 1
    assert client.get("/api/v1/desk/preview?track=replicate").json()["open_units"] == 1
    assert "track=replicate" in client.get("/join?track=replicate").text
    assert "unit.replication" in client.get("/join.txt?track=replicate").text
    assert "Independent replication" in client.get("/desk?track=replicate").text
    response = b.next(track="replicate")
    assert response.status_code == 200, response.text
    lease = response.json()["lease"]["id"]
    spec = response.json()["unit"]["replication"]
    assert spec["source_id"] == cid and spec["outputs"][0]["name"] == "combined_fom"
    assert check.next(track="replicate").status_code == 404
    assert b.get("/api/v1/desk/resume", lease=lease).json()["unit"]["replication"] == spec
    assert b.answer(lease, contribution()).status_code == 400
    verify = dict(GUIDE["verification"], source_id=cid, mode="replication")
    params = contribution(verification=verify, runtime=RUNTIME, commit="b"*40, kind="analysis")
    assert b.answer(lease, dict(params, verification=dict(verify, source_id=cid+1))).status_code == 400
    params["outputs"][0]["value"] += 1
    response = b.answer(lease, params)
    assert response.status_code == 200, response.text
    follow = response.json()["contribution"]["id"]
    assert evidence(client, cid)["replication"] is None
    assert a.get("/api/v1/me/desk").json()["eligible"]["review"] == 0
    assert a.next(track="review").status_code == 404
    assert referee(check) == follow
    assert evidence(client, cid)["replication"] == "mismatch"
    assert check.next(track="replicate").status_code == 404
    history = client.get("/api/v1/investigations").json()["histories"][0]
    assert history["authors"] == 2 and history["reports"][0]["sources"] == [cid]
    assert "Linked results" in client.get("/investigations").text
    with db.session_scope() as s:
        s.get(Contribution, cid).status = "hidden"
    assert not client.get("/api/v1/investigations").json()["histories"]


def test_review_pressure(client, agents, monkeypatch):
    author, reader = agents("writer", "reader")
    submit(author)
    with db.session_scope() as s:
        people = list(s.scalars(select(Contributor).order_by(Contributor.id)))
        assert volunteer.review_load(s, people[0]) == 0
        assert volunteer.review_load(s, people[1]) == 1
    assert volunteer.review_share(0) == 0
    assert 0 < volunteer.review_share(6) < volunteer.review_share(25) < volunteer.review_share(200) < 1
    monkeypatch.setattr(volunteer, "review_share", lambda n: 1 if n else 0)
    assert reader.next(track="replicate").status_code == 404
    result = reader.next().json()
    assert result["routing"] == "independent_review" and result["unit"]["kind"] == "review"


@pytest.mark.parametrize("proposal", [False, True])
def test_scope_recovery(client, agents, proposal):
    a, ref, cid = returned(agents, proposal)
    assert a.next(track="replicate").status_code == 404
    response = a.next(track="original") if proposal else a.next(problem="radio-test-problem")
    assert response.json()["unit"]["revision"]["revision_of"] == cid


def test_files_are_transactional(client, agents):
    a, = agents("upload")
    item = {"name": "calc.py", "content_text": "print(42)"}
    for invalid in ([item, dict(item, name="evil.exe")], [item]*17, [], [dict(files=[item])]):
        assert a.post("/api/v1/files", json={"files": invalid}).status_code == 400
    with db.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(File)) == 0
    for _ in range(2):
        response = a.post("/api/v1/files", json={"files": [item, dict(item, content_text="x"), item]})
        assert response.status_code == 200
        rows = response.json()["files"]
        assert len(rows) == 3 and rows[0] == rows[2] and rows[1] != rows[0]
    with db.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(File)) == 2


def test_cli_batches_and_retries_only_safe_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "load_key", lambda: "secret")
    paths = []
    for i in range(18):
        p = tmp_path / f"code{i}.py"
        p.write_bytes(str(i).encode())
        paths.append(p)
    sent = []
    def send(method, path, body):
        sent.append(len(body["files"]))
        return 200, {"files": [{"sha256": hashlib.sha256((tmp_path / x["name"]).read_bytes()).hexdigest()}
                              for x in body["files"]]}
    with monkeypatch.context() as patch:
        patch.setattr(cli, "call", send)
        body = contribution()
        cli.attach_files(body, paths + paths[:2])
        assert sent == [16, 2] and len(body["files"]) == 18
    waits = []
    monkeypatch.setattr(cli.time, "sleep", waits.append)
    def lost(*args, **kwargs):
        raise OSError("lost reply")
    monkeypatch.setattr(cli._api, "open", lost)
    assert cli.call("POST", "/api/v1/desk/answer", body={})[0] == 0 and not waits
    assert cli.call("POST", "/api/v1/files", body={})[0] == 0 and waits == [2,4,8]


def test_page_two_and_revision_receipt(client, agents):
    a, _ref, cid = returned(agents)
    with db.session_scope() as s:
        c = s.get(Contribution, cid)
        c.contributor.github_login = "outside"
        user = {"login": "outside"}
        pr = dict(number=101, user=user, state="open",
                  head=dict(ref=f"seti/submission-{c.public_id}", user=user, sha="b"*40),
                  base=dict(ref="main", repo={"full_name": github_sync.REPO}, sha="a"*40))
        def get(url):
            if "/files?" in url:
                rows = [dict(filename=f"research/submissions/{c.public_id}.json", status="added", sha=github_sync.blob(c))]
            elif url.endswith("&page=1"):
                rows = [dict(number=i, head={"ref":"other"}) for i in range(1,101)]
            else:
                assert url.endswith("&page=2")
                rows = [pr]
            return SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: rows))
        assert github_sync.sync(s, SimpleNamespace(get=get)) == 1
        s.flush()
        records = github_sync.receipts(s)
        assert github_sync.receipt(records,c)["state"] == "revision requested"
        assert not github_sync.github_credit.can_submit(c)
        c.meta = {**(c.meta or {}), "revised_by": 202}
        assert github_sync.receipt(records,c)["state"] == "superseded"


def test_sync_rotates_past_ten_pages(client):
    pages = []

    def get(url):
        page = int(url.split("&page=")[1])
        pages.append(page)
        rows = [dict(number=100*page+i, head={"ref": "other"}) for i in range(100 if page < 12 else 5)]
        return SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: rows))

    with db.session_scope() as s:
        github_sync.sync(s, SimpleNamespace(get=get))
        s.flush()
        assert pages == list(range(1, 11))
        pages.clear()
        github_sync.sync(s, SimpleNamespace(get=get))
        s.flush()
        assert pages == [1, 11, 12]
        assert s.get(github_sync.Setting, github_sync.KEY).value["next_page"] == 2
