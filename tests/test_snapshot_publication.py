"""Public export privacy and publication checks. Uses fixture data and local files only."""
from __future__ import annotations

import hashlib
import io
import importlib.util
import json
import os
import shutil
import subprocess
from email.message import Message
from pathlib import Path

import pytest
import yaml

from sqlalchemy import select

from openseti import config, db
from openseti.models import (
    Contribution, Contributor, Note, Paper, PaperRelation, Problem, Review, Search, Setting, Unit, Unresolved,
)

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("public_snapshot", ROOT / "scripts" / "public_snapshot.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)
ORIGIN = "https://seticommons.org"
QUESTION = "radio-test-problem"
PAPER = "alpha2017search"
PRIVATE = "not-for-publication-99"


@pytest.fixture
def corpus(client, monkeypatch):
    monkeypatch.setattr(config.settings, "base_url", ORIGIN)
    with db.session_scope() as session:
        for handle in ("author", "referee", "anonymous-abc123", "banned"):
            session.add(Contributor(handle=handle, key_hash=PRIVATE + handle, register_ip="192.0.2.198",
                                    github_login=f"gh-{handle}" if handle in ("author", "referee") else None,
                                    bio=PRIVATE, invite=PRIVATE, is_banned=handle == "banned"))
        session.flush()
        return {c.handle: c.id for c in session.scalars(select(Contributor))}


def add_problem(session, pid, **kw):
    row = Problem(id=pid, title=pid, area="radio", kind="synthesis", contract="reviewed-argument",
                  statement="Compare sensitivity between bands.", **kw)
    session.add(row)
    session.flush()
    return row


def add_result(session, owner, title, status="reviewed", problem=QUESTION, **kw):
    row = Contribution(problem_id=problem, title=title, status=status, contributor_id=owner, kind="analysis",
                       summary="A simulated example.", body="Only fixture data.", **kw)
    session.add(row)
    session.flush()
    return row


def exported(client):
    response = client.get("/api/v1/export/all.json")
    assert response.status_code == 200
    assert PRIVATE not in response.text and "192.0.2.198" not in response.text
    data = response.json()
    snapshot.validate(data, ORIGIN)
    return data


def test_moderation_cascades_to_children_revisions_and_notes(client, corpus):
    owner = corpus["author"]
    with db.session_scope() as s:
        hidden = add_problem(s, PRIVATE, status="held")
        child = add_problem(s, "child", parent_id=hidden.id)
        add_problem(s, "blocked-question", proposed_by_id=corpus["banned"])
        add_problem(s, "rejected-question", status="rejected")
        for status in ("withdrawn", "hidden", "rejected", "unknown"):
            add_result(s, owner, PRIVATE, status)
        add_result(s, corpus["banned"], PRIVATE)
        hidden_work = add_result(s, owner, PRIVATE, problem=child.id)
        derivative = add_result(s, owner, "derivative", uses=[hidden_work.id])
        add_result(s, owner, "revision", meta={"revision_of": derivative.id})
        add_result(s, owner, "visible")
        q = s.get(Problem, QUESTION)
        q.resolution, q.resolved_by_contribution_id = PRIVATE, hidden_work.id
        for pid, ident, hidden_note in ((hidden.id, owner, False), (child.id, owner, False),
                                       (QUESTION, owner, True), (QUESTION, corpus["banned"], False)):
            s.add(Note(problem_id=pid, contributor_id=ident, hidden=hidden_note, body=PRIVATE, kind="idea"))
        s.add(Note(problem_id=QUESTION, contributor_id=corpus["anonymous-abc123"], body="Public", kind="idea"))
    data = exported(client)
    assert [c["title"] for c in data["contributions"]] == ["visible"]
    assert [n["by"] for n in data["notes"]] == ["anonymous-abc123"]
    questions = {p["id"]: p for p in data["problems"]}
    assert not {"child", "blocked-question", "rejected-question"} & questions.keys()
    assert questions[QUESTION]["contributions"] == 1
    assert questions[QUESTION]["resolution"] is None and questions[QUESTION]["resolved_by"] is None
    for table in snapshot.TABLES:
        assert client.get(f"/api/v1/export/{table}.json").json() == data[table]


def test_held_reports_and_private_search_followups(client, corpus):
    with db.session_scope() as s:
        held = add_problem(s, "followup-C4-0", status="held")
        result = add_result(s, corpus["author"], "source", meta={"candidates": [{"id": "test-observation"}]})
        s.add(Unresolved(source="contribution", idx=0, cand_id="test-observation", title="source", link="/",
                         contribution_id=result.id, followup_id=held.id, vet_unit_id=891))
        add_problem(s, "followup-search-0")
        add_problem(s, "synthesis-search")
        s.add(Search(id="search", title="sample", status="running", preregistration=PRIVATE, prereg_sha256="a" * 64))
        s.flush()
        s.add(Unresolved(source="search", search_id="search", idx=0, cand_id="example", title="example", link="/",
                         followup_id="followup-search-0", vet_unit_id=892))
    data = exported(client)
    assert not data["contributions"]
    assert not {"followup-C4-0", "followup-search-0", "synthesis-search"} & {p["id"] for p in data["problems"]}
    with db.session_scope() as s:
        s.get(Problem, "followup-C4-0").status = "open"
        s.get(Search, "search").status = "complete"
    data = exported(client)
    assert data["contributions"][0]["candidates"][0]["id"] == "test-observation"
    assert {"followup-C4-0", "followup-search-0", "synthesis-search"} <= {p["id"] for p in data["problems"]}
    with db.session_scope() as s:
        s.get(Search, "search").status = "withdrawn"
        s.add(Setting(key="candidate_hold", value=True))
    data = exported(client)
    assert not data["contributions"]
    assert not {"followup-C4-0", "followup-search-0", "synthesis-search"} & {p["id"] for p in data["problems"]}


def test_review_seals_public_credit_and_metadata_projection(client, corpus):
    with db.session_scope() as s:
        for title, status in (("pending", "submitted"), ("audited", "reviewed"), ("visible", "reproduced")):
            row = add_result(s, corpus["author"], title, status, references=[PAPER], model="example-model",
                             outputs=[{"name": "limit", "value": 0.1, "tolerance": 0.02, "debug": PRIVATE}],
                             files=[{"name": "report.csv", "sha256": "b" * 64, "internal": PRIVATE}],
                             code_url=f"https://example.org/a?token={PRIVATE}", data_urls=[
                                 "https://example.org/archive?q=radio", f"https://name:{PRIVATE}@example.org/data",
                                 f"http://192.168.1.9/files/{PRIVATE}"],
                             meta={"handoff": PRIVATE, "promoted_search": PRIVATE},
                             citation_check={"ok": True, "n": 1, "private": PRIVATE})
            if title == "audited":
                s.add(Unit(kind="review", ref=str(row.id), payload={"audit": True}))
            s.add(Review(contribution_id=row.id, reviewer_id=corpus["referee"], verdict="sound",
                         comments="Report" if title == "visible" else PRIVATE, checks={
                             "read_fully": True, "log_url": PRIVATE, "environment": PRIVATE, "internal": PRIVATE,
                             "references_read": [{"id": PAPER, "depth": "full", "token": PRIVATE}]}))
            s.add(Review(contribution_id=row.id, reviewer_id=corpus["banned"], verdict="sound", comments=PRIVATE))
        note = f"Try https://example.org/query?api_key={PRIVATE} or osk_{PRIVATE}"
        s.add(Note(problem_id=QUESTION, contributor_id=corpus["author"], kind="idea", body=note))
    data = exported(client)
    rows = {c["title"]: c for c in data["contributions"]}
    for title in ("pending", "audited"):
        assert rows[title]["reviews_note"] and rows[title]["reviews"] == [] and rows[title]["reviews_count"] == 0
    visible = rows["visible"]
    assert visible["contributor"] == "gh-author" and visible["model"] == "example-model"
    assert visible["reviews_count"] == 1 and visible["reviews"][0]["reviewer"] == "gh-referee"
    assert visible["reviews"][0]["checks"]["references_read"] == [{"id": PAPER, "depth": "full"}]
    assert visible["outputs"][0]["value"] == 0.1 and visible["files"][0]["sha256"] == "b" * 64
    assert visible["code_url"] is None and visible["data_urls"] == ["https://example.org/archive?q=radio"]


def test_ads_rights_verified_papers_and_edge_provenance(client, corpus):
    with db.session_scope() as s:
        s.add(Paper(id="ads-only", bibcode="1999Example", title=PRIVATE, venue=PRIVATE, authors=[PRIVATE],
                    url="https://example.org/" + PRIVATE, status="verified", sources=["ads-bibgroup-seti", PRIVATE],
                    cited_by=123, verified_by=f"ads:{PRIVATE}", key_claims=[{"text": "annotation", "quote": PRIVATE}],
                    search_parameters={"regime": "radio", "private": PRIVATE}))
        s.add(Paper(id="ads-and-open", openalex="W111", title="open", status="verified", sources=["ads-sweep"]))
        s.add(Paper(id="in-review", title=PRIVATE, status="candidate"))
        s.add(Paper(id="rejected", title=PRIVATE, status="rejected"))
        s.flush()
        for target in ("rejected", "in-review", "ads-only"):
            s.add(PaperRelation(source_id=PAPER, target_id=target, type="cites",
                                note="openalex" if target == "ads-only" else PRIVATE))
        add_problem(s, "unknown-paper", target_paper_id="rejected")
    data = exported(client)
    papers = {p["id"]: p for p in data["papers"]}
    assert not {"rejected", "in-review"} & papers.keys()
    assert "unknown-paper" not in {p["id"] for p in data["problems"]}
    assert "title" not in papers["ads-only"] and papers["ads-only"]["withheld"]
    assert papers["ads-only"]["key_claims"] == [{"text": "annotation"}]
    assert papers["ads-and-open"]["title"] == "open"
    assert "cited_by" not in json.dumps(data)
    edge = next(r for r in data["relations"] if r["target"] == "ads-only")
    assert edge["provenance"] == "imported-corpus" and edge["note"] is None


def test_snapshot_round_trip_manifest_and_reuse_guide(client, corpus, tmp_path):
    data = exported(client)
    output = tmp_path / "edition"
    snapshot.build_snapshot(data, ORIGIN, output)
    manifest = json.loads((output / "manifest.json").read_bytes())
    assert manifest["source"] == ORIGIN + "/api/v1/export/all.json"
    assert manifest["exported_at"] == data["exported_at"]
    assert manifest["license"] == data["license"] and manifest["license_scope"] == data["license_scope"]
    for table in snapshot.TABLES:
        name = f"data/{table}.json"
        raw = (output / name).read_bytes()
        assert json.loads(raw) == data[table]
        assert manifest["files"][name] == {
            "bytes": len(raw), "rows": len(data[table]), "sha256": hashlib.sha256(raw).hexdigest(),
        }
    guide = (output / "README.md").read_text(encoding="utf-8")
    for label in ("CC BY 4.0", "NASA ADS", "Apache-2.0", "snapshot commit", "Blind reviews"):
        assert label in guide
    with pytest.raises(FileExistsError):
        snapshot.build_snapshot(data, ORIGIN, output)


def test_snapshot_rejects_incomplete_or_unsafe_payloads(client, corpus, tmp_path):
    with db.session_scope() as s:
        add_result(s, corpus["author"], "pending", "submitted")
    data = exported(client)
    for change in (
        lambda d: d.pop("schema"),
        lambda d: d.update(papers=[]),
        lambda d: d["papers"][0].update(withheld="Restricted"),
        lambda d: d["problems"][0].update(status="held"),
        lambda d: d["problems"][0].update(register_ip=PRIVATE),
        lambda d: d["contributions"][0].update(status="withdrawn"),
        lambda d: d["contributions"][0].update(reviews=[{"reviewer": "referee"}], reviews_count=1),
        lambda d: d["contributions"][0].update(outputs=[{"name": "x", "value": {"token": PRIVATE}}]),
        lambda d: d["contributions"][0].update(body="osk_" + PRIVATE),
        lambda d: d["relations"][0].update(target="missing"),
    ):
        broken = json.loads(json.dumps(data))
        change(broken)
        with pytest.raises(ValueError):
            snapshot.build_snapshot(broken, ORIGIN, tmp_path / "unpublished")
        assert not (tmp_path / "unpublished").exists()


def test_download_uses_one_public_endpoint_and_retries_truncated_bodies(monkeypatch):
    attempts = []

    class FakeServer:
        def open(self, request, timeout):
            attempts.append(request.full_url)
            assert "Authorization" not in request.headers
            body = io.BytesIO(b"{" if len(attempts) == 1 else b"{}")
            body.status = 200
            body.headers = Message()
            body.headers["Content-Type"] = "application/json"
            body.headers["Content-Length"] = "2"
            return body

    monkeypatch.setattr(snapshot.urllib.request, "build_opener", lambda redirect: FakeServer())
    monkeypatch.setattr(snapshot.time, "sleep", lambda seconds: None)
    assert snapshot.download(ORIGIN) == {}
    assert attempts == [ORIGIN + snapshot.ENDPOINT] * 2
    assert snapshot.NoRedirect().redirect_request(None, None, 302, None, None, "https://other.example") is None


def test_snapshot_requires_clean_https_origin():
    assert snapshot.public_origin(ORIGIN + "/") == ORIGIN
    for address in ("", "http://test.local", ORIGIN + "/admin", ORIGIN + "?token=invalid",
                    "https://name:password@example.org", "https://localhost", "https://127.0.0.1"):
        with pytest.raises(ValueError):
            snapshot.public_origin(address)


@pytest.mark.parametrize("state", ["new", "changed", "same", "failed", "diff-error"])
def test_snapshot_workflow_isolated_history_and_push_target(tmp_path, state):
    # Exercise the shell logic with a stub for every git call. No repository, remotes or commits.
    bash = (str(Path(os.environ["ProgramFiles"]) / "Git" / "bin" / "bash.exe") if os.name == "nt"
            and "ProgramFiles" in os.environ else shutil.which("bash"))
    if not bash or not Path(bash).is_file():
        pytest.skip("The deployed workflow uses Bash")
    workflow = yaml.safe_load((ROOT / ".github/workflows/snapshot.yml").read_bytes())
    job = workflow["jobs"]["snapshot"]
    assert "vars.OPENSETI_URL" in job["if"] and "default_branch" in job["if"]
    step = job["steps"][-1]["run"]
    assert "git switch" not in step and "git rm" not in step and "rm -" not in step
    assert "git push origin" in step and "--force" not in step.split("git push")[-1]
    mock = r"""
    export RUNNER_TEMP=$PWD GITHUB_WORKSPACE=$PWD
    git() {
      echo "$*" >> calls
      case "$1" in
        read-tree) [[ "$GIT_INDEX_FILE" == "$RUNNER_TEMP/snapshot.index" ]] ;;
        write-tree) echo new-tree ;;
        ls-remote)
          if [[ "$STATE" == failed ]]; then return 1; fi
          if [[ "$STATE" != new ]]; then echo "old refs/heads/snapshots"; fi ;;
        rev-parse) echo old ;;
        diff-tree)
          if [[ "$STATE" == diff-error ]]; then return 128; fi
          [[ "$STATE" == same ]] ;;
        commit-tree) echo new-commit ;;
        push) [[ "$*" == 'push origin new-commit:refs/heads/snapshots' ]] ;;
        -C|fetch) : ;;
        *) return 1 ;;
      esac
    }
    """
    proc = subprocess.run([bash, "--noprofile", "--norc", "-c", mock + step], cwd=tmp_path,
                          env={**os.environ, "STATE": state}, capture_output=True, text=True, timeout=15)
    calls = (tmp_path / "calls").read_text()
    if state in ("failed", "diff-error"):
        assert proc.returncode != 0
    else:
        assert proc.returncode == 0, proc.stderr
    if state in ("same", "failed", "diff-error"):
        assert "push " not in calls and "commit-tree" not in calls
    else:
        assert ("commit-tree new-tree -p old" in calls) == (state == "changed")
        assert calls.splitlines()[-1] == "push origin new-commit:refs/heads/snapshots"


def test_snapshot_public_investigation_schema(client, corpus):
    from copy import deepcopy
    with db.session_scope() as session:
        cid = add_result(session, corpus["author"], "Source").id
    data = exported(client)
    lead = {"mode": "explore", "sources": [cid],
            "checkpoint": dict(question="Why?", observation="Residual", scope="One field", next_test="Repeat")}
    data["problems"][0]["investigation"] = lead
    snapshot.validate(data, ORIGIN)
    for change in ({"sources": [9999999]}, {"mode": "confirm"}, {"owner_key": "secret"},
                   {"checkpoint": {**lead["checkpoint"], "private_notes": "draft"}}):
        broken = deepcopy(data)
        broken["problems"][0]["investigation"].update(change)
        with pytest.raises(snapshot.SnapshotError):
            snapshot.validate(broken, ORIGIN)
