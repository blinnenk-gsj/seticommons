"""The privileged worker must fail closed before writing to the public repository."""
import hashlib
import json
from types import SimpleNamespace as NS

import pytest

from openseti import github_credit as credit
from scripts import merge_research as worker


def test_science_gate(monkeypatch):
    monkeypatch.setattr(credit, "can_submit", lambda c: c.status in {"submitted", "reviewed", "accepted"})
    monkeypatch.setattr(credit, "can_vote", lambda r: True)
    monkeypatch.setattr(credit, "audit_pending", lambda db, c: c.audit)
    monkeypatch.setattr(credit, "reproduction_opened", lambda db, c: c.rerun)
    c = NS(status="accepted", contributor_id=7, reviews=[], audit=False, rerun=False)
    assert credit.merge_state(None, c) == "awaiting_review"
    vote = NS(reviewer_id=7, reviewer=None, kind="review", checks={}, verdict="sound")
    c.reviews = [vote]
    assert credit.merge_state(None, c) == "awaiting_review"
    vote.reviewer_id = 8
    c.status = "reviewed"
    assert credit.merge_state(None, c) == "ready"
    c.audit = True
    assert credit.merge_state(None, c) == "ready"
    # A second reader cannot substitute for the original independent referee.
    vote.checks = {"audit": True}
    assert credit.merge_state(None, c) == "awaiting_review"
    vote.checks = {}
    c.rerun = True
    assert credit.merge_state(None, c) == "awaiting_reproduction"
    c.reviews.append(NS(reviewer_id=9, reviewer=None, kind="reproduce", reproduced=True, outputs_match=True))
    assert credit.merge_state(None, c) == "ready"
    vote.verdict = "revise"
    assert credit.merge_state(None, c) != "ready"
    for c.status in ("withdrawn", "submitted", "contested", "revise", "hidden"):
        assert credit.merge_state(None, c) != "ready"


@pytest.mark.parametrize("case", ["ready", "recover", "current", "protected", "draft", "extra", "spoof", "tampered", "stale", "changed",
                                  "main_moved", "wrong_repo", "blocked", "pending", "revoked", "dry", "request_changes"])
def test_pr_gate(case, monkeypatch):
    author = {"login": "tester"}
    repo = {"full_name": worker.REPO}
    base = {"sha": "1"*40, "ref": "main", "repo": repo}
    head = {"sha": "2"*40, "user": author, "repo": {"owner": author}}
    pr = dict(state="open", base=base, head=head, user=author, draft=case == "draft",
              changed_files=2 if case == "extra" else 1, commits=1, deletions=0,
              mergeable=True, mergeable_state="blocked" if case == "blocked" else "clean")
    if case == "wrong_repo":
        repo["full_name"] = "other/repo"
    raw = b'{"id":"C-00008","github":"tester"}'
    digest = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
    gates = []
    reads = []
    writes = []

    def site(cid, name):
        assert cid == 8
        if name == "submission":
            return raw
        gates.append(cid)
        pending = case == "pending" or (case == "revoked" and len(gates) > 1)
        return json.dumps(dict(id="C-00008", github="tester", state="awaiting_audit" if pending else "ready",
                               sha256=hashlib.sha256(raw).hexdigest())).encode()

    def github(path, body=None):
        if path == "pulls/3":
            reads.append(path)
            if case == "changed" and len(reads) > 1:
                return dict(pr, head=dict(head, sha="3"*40))
            return pr
        if path.startswith("compare/"):
            return dict(ahead_by=2, behind_by=1, files=[dict(filename="README.md" if case == "current"
                                                              else ".github/workflows/ci.yml")])
        if path == "branches/main":
            return {"protected": case == "protected"}
        if path == "git/ref/heads/main":
            return {"object": {"sha": ("5" if case == "main_moved" and len(reads) > 1 else "4") * 40}}
        if "/files?" in path:
            return [dict(status="added", filename="research/submissions/C-00008.json",
                         sha="bad" if case == "tampered" else digest)]
        if "/reviews?" in path:
            return [{"state": "CHANGES_REQUESTED"}] if case == "request_changes" else []
        if path.startswith("commits/"):
            return {"author": {"login": "other"} if case == "spoof" else author}
        assert path == "pulls/3/merge" and body["sha"] == head["sha"]
        writes.append(path)
        return {"merged": True}

    monkeypatch.setattr(worker, "site", site)
    monkeypatch.setattr(worker, "github", github)

    def read_tree(pr, main):
        assert main == "4" * 40 and main != pr["base"]["sha"]
        return 8, b"stale" if case == "stale" else raw

    monkeypatch.setattr(worker, "read_tree", read_tree)
    state = worker.process(3, case != "dry", recovery=case in {"recover", "current", "protected"})
    assert (state == "merged") == (case in {"ready", "recover"})
    assert len(writes) == int(case in {"ready", "recover"})


def test_merge_tree_uses_current_main_and_rejects_extra_changes(tmp_path):
    import subprocess

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), "-c", "user.name=Test", "-c", "user.email=test@example.org",
             "-c", "core.autocrlf=false", "-c", "commit.gpgSign=false", *args])

    git("init", "-q", "-b", "target")
    git("commit", "--allow-empty", "-qm", "base")
    git("checkout", "-qb", "submission")
    record = tmp_path / "research" / "submissions" / "C-00092.json"
    record.parent.mkdir(parents=True)
    record.write_bytes(b"{}\n")
    git("add", "research")
    git("commit", "-qm", "submission")
    head = git("rev-parse", "HEAD").strip().decode()
    git("checkout", "-q", "target")
    stale = git("rev-parse", "HEAD").strip().decode()
    (tmp_path / "README.md").write_bytes(b"updated")
    git("add", "README.md")
    git("commit", "-qm", "advance main")
    base = git("rev-parse", "HEAD").strip().decode()
    assert worker.inspect_tree(git, head, base) == (92, b"{}\n")
    with pytest.raises(ValueError, match="branch changed"):
        worker.inspect_tree(git, head, stale)
    git("checkout", "-q", "submission")
    (tmp_path / "extra").write_bytes(b"other")
    git("add", "extra")
    git("commit", "-qm", "extra file")
    with pytest.raises(ValueError, match="branch changed"):
        worker.inspect_tree(git, head, base)
    with pytest.raises(ValueError, match="one new submission"):
        worker.inspect_tree(git, git("rev-parse", "HEAD").strip().decode(), base)


def test_pending_calculation_rechecks_all_gates(monkeypatch):
    waits = []
    monkeypatch.setattr(worker.time, "sleep", waits.append)
    for final in ("merged", "mismatch", "awaiting independent checks", "waiting for GitHub"):
        outcomes = iter(["calculating", final])
        monkeypatch.setattr(worker, "process", lambda n, apply: next(outcomes))
        assert worker.run_one(3, True) == final
    assert waits == [2]*4
    monkeypatch.setattr(worker, "process", lambda n, apply: "calculating")
    assert worker.run_one(3, True) == "calculating"
    assert waits[-4:] == [2, 4, 8, 12]


def test_recovery_refuses_ci_or_different_login(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "argv", ["worker", "--recover-stale", "--apply"])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(SystemExit, match="trusted maintainer"):
        worker.main()
    for key in ("GITHUB_ACTIONS", "GITHUB_REPOSITORY", "CI"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(worker.subprocess, "check_output", lambda *a, **kw: b"other")
    with pytest.raises(SystemExit, match="repository owner"):
        worker.main()


def test_explicit_targets_are_bounded():
    assert worker.targets("33,34,33") == [33, 34]
    for bad in ("0", "1, 2", "1,", "a", "1,"*20 + "2"):
        with pytest.raises(SystemExit):
            worker.targets(bad)
