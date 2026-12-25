"""The archive can follow a revision, never grant it clearance or publish for an author."""
import hashlib
import json
from pathlib import Path

import pytest

from openseti import db
from openseti.models import Contribution, Contributor
from scripts import merge_research as worker
from test_github_pr import cli  # noqa: F401


def test_archive_visibility_and_chain(client, agents):
    agents("observer")
    with db.session_scope() as s:
        owner = s.query(Contributor).one()
        owner.github_login = "observer"
        items = []
        for i in range(3):
            c = Contribution(contributor_id=owner.id, problem_id="radio-test-problem", kind="result",
                             title="A test", summary="visible", body="no private data", status="revise" if i<2 else "submitted")
            s.add(c)
            s.flush()
            if items:
                items[-1].meta = {**(items[-1].meta or {}), "revised_by": c.id}
                c.meta = {"revision_of": items[-1].id}
            items.append(c)
        a, b, c = [it.id for it in items]
    url = f"/contributions/{a}/archive-state.json"
    r = client.get(url)
    assert r.headers["cache-control"] == "no-store"
    assert set(r.json()) == {"github", "chain"}
    rows = r.json()["chain"]
    assert [x["state"] for x in rows] == ["revise", "revise", "awaiting_review"]
    assert all(set(x) == {"id", "state", "blob", "pull"} for x in rows)
    assert client.get(f"/contributions/{a}/merge.json").status_code == 404
    with db.session_scope() as s:
        s.get(Contribution, c).status = "contested"
    assert client.get(url).json()["chain"][-1]["state"] == "contested"
    with db.session_scope() as s:
        s.get(Contribution, c).status = "withdrawn"
    assert client.get(url).status_code == 404
    with db.session_scope() as s:
        s.get(Contribution, c).status = "reviewed"
        s.get(Contribution, c).meta = {"revision_of": a}
    assert client.get(url).status_code == 404
    with db.session_scope() as s:
        s.get(Contribution, b).meta = {"revision_of": a, "revised_by": a}
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("case", ["dry", "missing", "pending", "merged", "contested", "revise", "foreign",
                                 "bad_file", "stale", "changed", "main_mismatch", "gate_revoked", "manual_body",
                                 "rerun", "duplicate", "wrong_author", "forged_successor", "manual_close", "ready"])
def test_verified_lifecycle(case, monkeypatch):
    author = {"login": "sky", "id": 12}
    raw = b'{"id":"C-00002","github":"sky"}'
    blob = hashlib.sha1(b"blob %d\0" % len(raw)+raw, usedforsecurity=False).hexdigest()
    rows = [{"id":"C-00001","blob":"1"*40,"state":"revise","pull":1},
            {"id":"C-00002","blob":blob,"state":"ready","pull":2}]
    if case in ("contested", "revise", "rerun", "ready"):
        rows = rows[:1]
        rows[0]["state"] = "awaiting_reproduction" if case == "rerun" else case
    if case == "missing":
        rows[1]["pull"] = None
    if case == "pending":
        rows[1]["state"] = "awaiting_review"
    writes, reads, merges = [], [], []
    body = f"[Read C-00001 and check its current review status]({worker.SITE}/contributions/1)."
    if case == "manual_body":
        body = "Handwritten text"
    if case == "duplicate":
        body += "\n\n<!-- seticommons-revision -->\nLatest revision [C-00002](https://seticommons.org/contributions/2) · #2\n<!-- /seticommons-revision -->"
    def gh(path):
        if path.startswith("pulls?"):
            return []
        if path.startswith("commits/"):
            return {"author": author if case != "wrong_author" else {"id": 222}}
        if path.startswith("contents/"):
            return {"type": "file", "sha": blob if case != "main_mismatch" else "0"*40}
        n = int(path.split("/")[1])
        if "/files?" in path:
            return [{"filename":f"research/submissions/C-{n:05d}.json","status":"added",
                     "sha":"0"*40 if case == "bad_file" or (n == 2 and case == "forged_successor")
                           else ("1"*40 if n == 1 else blob)}]
        reads.append(n)
        merged = n == 2 and case not in ("pending", "manual_close")
        sha = "7"*40 if case == "changed" and reads.count(1)>1 else str(n)*40
        return {"number":n, "state":"closed" if merged or (case=="manual_close" and n==2) else "open",
                "merged_at":"date" if merged else None,"draft":False,"user":author,
                "head":{"sha":sha,"repo":{"owner":author},"user":author},
                "base":{"ref":"main","repo":{"full_name":worker.REPO}}, "changed_files":1,"commits":1,
                "deletions":0,"labels":[{"name":"keep"}, {"name":worker.LABELS["superseded" if case=="duplicate" else "revise"]}],
                "body":body}
    def site(cid, name):
        if name == "submission":
            return raw
        if name == "merge":
            return json.dumps({"id":"C-00002","github":"sky","sha256":hashlib.sha256(raw).hexdigest(),
                               "state":"contested" if case=="gate_revoked" else "ready"})
        if case == "stale" and reads.count(1)>1:
            return json.dumps({"github":"sky","chain":rows[:1]})
        return json.dumps({"github":"other" if case=="foreign" else "sky","chain":rows})
    monkeypatch.setattr(worker, "github", gh)
    monkeypatch.setattr(worker, "site", site)
    monkeypatch.setattr(worker, "update", lambda path,m,d=None: writes.append((path,m,d)))
    monkeypatch.setattr(worker, "run_one", lambda n,a: merges.append(n))
    if case in ("foreign","bad_file"):
        with pytest.raises(ValueError):
            worker.synchronize(1, True)
        assert not writes
        return
    worker.synchronize(1, case != "dry")
    assert merges == ([1] if case=="ready" else [])
    patches = [d for _,m,d in writes if m=="PATCH"]
    assert bool(any(d.get("state")=="closed" for d in patches)) == (case in ("merged","manual_body","duplicate"))
    assert not any("keep" in path for path,_,_ in writes)
    if case in ("dry","stale","changed","wrong_author"):
        assert not writes
    if case in ("duplicate","manual_body"):
        assert patches == [{"state":"closed"}]
    if case=="pending":
        assert "#2" in patches[0]["body"]
    if case in ("missing", "forged_successor", "manual_close"):
        assert "awaiting author PR" in patches[0]["body"]


def test_author_catchup_only_publishes_matching_open_revisions(cli, monkeypatch):
    owner = {"login":"alice"}
    def gh(path):
        if path == "user":
            return owner
        if "pulls?" in path:
            return [dict(user=owner,head={"user":owner},number=n,draft=False) for n in (1,2,3)]
        n = int(path.split("/pulls/")[1].split("/")[0])
        return [{"status":"added","filename":f"research/submissions/C-{n:05d}.json","sha":str(n)*40}]
    def call(method,path,auth):
        assert not auth and method=="GET"
        n = int(path.split("/")[2])
        return 200, {"github":"alice","chain":[{"id":f"C-{n:05d}","blob":str(n)*40,"state":"revise"},
                       {"id":"C-00009","state":"contested" if n==3 else "ready","pull":None}]}
    calls = []
    monkeypatch.setattr(cli, "_gh", gh)
    monkeypatch.setattr(cli, "call", call)
    monkeypatch.setattr(cli, "github_pr", lambda n,publish,check: calls.append((n,publish,check)))
    cli.github_revisions()
    cli.github_revisions(True)
    assert calls == [(9,False,True),(9,True,False)]


def test_only_trusted_schedule_runs_privileged_sync():
    workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
    yml = (workflows/"reviewed.yml").read_text()
    assert "pull_request" not in yml and "schedule:" in yml and "refs/heads/main" in yml
    assert "--sync --apply" in yml and "persist-credentials: false" in yml
    assert not (workflows/"submission.yml").exists()
