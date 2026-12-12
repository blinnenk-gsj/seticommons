"""Publication uses a contributor's own gh session and only an allowlisted public report."""
import base64
import importlib.util
import json
from pathlib import Path

import pytest

from openseti import db
from openseti.models import Contribution, Contributor, Problem


@pytest.mark.parametrize("url", ["/join.txt", "/join.txt?track=star", "/protocol.txt"])
def test_agent_instructions_cover_both_pr_paths(client, url):
    text = client.get(url).text
    assert "offer once in your report" in text
    assert "Only proceed with explicit permission" in text
    assert "Never publish reviews" in text
    assert "python seticommons.py answer LEASE answer.json --github" in text
    assert "python seticommons.py github-pr NUMBER --publish" in text
    assert "Never resend a recorded answer" in text
    assert "Report the PR link and state" in text
    if url.startswith("/join"):
        assert len(text.splitlines()) < 90
        assert text.index("4. GitHub PR") < text.index("5. STOP AND REPORT")


@pytest.mark.parametrize("track", ["review", "read"])
def test_non_submission_tracks_skip_publication(client, track):
    text = client.get(f"/join.txt?track={track}").text
    assert "Skip this step" not in text
    assert ("COMPLETE THE BLIND REVIEW" if track == "review" else "SUBMIT THE PAPER EXTRACTION") in text
    assert text.count("POST /api/v1/desk/answer?lease=") == 1
    assert "GitHub PR (optional)" not in text
    assert "--github" not in text and "--publish" not in text


@pytest.fixture
def cli(monkeypatch):
    spec = importlib.util.spec_from_file_location("pr_cli", Path(__file__).parents[1] /
                                                 "openseti/static/seticommons.py")
    client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(client)
    monkeypatch.delenv("OPENSETI_URL", raising=False)
    return client


def test_submission_is_public_and_stable(client, agents):
    agents("reporter")
    with db.session_scope() as s:
        who = s.query(Contributor).one()
        who.github_login = "observer"
        report = Contribution(contributor_id=who.id, problem_id="radio-test-problem", kind="result",
                              title="A test", summary="Public", body="longer text", status="submitted")
        s.add(report)
        s.flush()
        cid = report.id
    path = f"/contributions/{cid}/submission.json"
    r = client.get(path)
    assert r.status_code == 200 and r.json()["github"] == "observer"
    assert "longer text" not in r.text and "review" not in r.text and "status" not in r.json()
    assert client.get(f"/contributions/{cid}/github.json").status_code == 404
    with db.session_scope() as s:
        s.get(Contribution, cid).status = "reviewed"
    assert client.get(path).content == r.content
    with db.session_scope() as s:
        s.get(Problem, "radio-test-problem").status = "held"
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("login", ["observer", "torlakciksahin"])
def test_local_github_flow(cli, monkeypatch, login):
    doc = {"github": login, "id": "C-00050", "type": "SETI Commons submission",
           "record": "https://seticommons.org/contributions/50", "summary": "Signal & noise", "title": "FAST @user #23"}
    def get(method, path, auth):
        assert method == "GET" and path == "/contributions/50/submission.json" and not auth
        return 200, doc
    monkeypatch.setattr(cli, "call", get)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    writes, previous = [], []
    account = "wrong"
    def gh(path, method="GET", data=None, missing=False):
        if path == "user":
            return {"login": account}
        if "/pulls?" in path:
            return previous
        if path == "repos/observer/seticommons":
            return {"parent": {"full_name": cli.GITHUB_PROJECT}} if writes else None
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "main-sha"}}
        if missing:
            return None
        assert method != "GET"
        writes.append((path, data))
        if path.endswith("/pulls"):
            previous.append(dict(html_url="https://github.com/example/pr", state="open"))
            return previous[0]
    monkeypatch.setattr(cli, "_gh", gh)
    assert cli.github_pr(50)["preview"] == doc
    with pytest.raises(SystemExit, match="does not match"):
        cli.github_pr(50, True)
    assert not writes
    account = login
    result = cli.github_pr(50, True)
    assert result["state"] == "open" and not result["existing"]
    assert len(writes) == (4 if login == "observer" else 3)
    assert writes[-3][1]["ref"] == "refs/heads/seti/submission-C-00050"
    assert writes[-2][0] == f"repos/{login}/seticommons/contents/research/submissions/C-00050.json"
    assert json.loads(base64.b64decode(writes[-2][1]["content"])) == doc
    assert writes[-1][1]["base"] == "main"
    assert writes[-1][1]["title"] == "C-00050 | FAST user 23"
    assert cli.github_pr(50, True)["existing"]
    assert len(previous) == 1


def test_private_work_and_review_do_not_publish(cli, monkeypatch):
    monkeypatch.setattr(cli, "_gh", lambda *args, **kw: pytest.fail("unexpected GitHub call"))
    monkeypatch.setattr(cli, "call", lambda *args, **kw: (404, {}))
    cli.publish_answer({"contribution": "C-00002", "review_recorded": True})
    with pytest.raises(SystemExit, match="eligible"):
        cli.github_pr(1, True)
    monkeypatch.setenv("OPENSETI_URL", "https://other.example")
    with pytest.raises(SystemExit, match="positive"):
        cli.github_pr(1, True)


def test_answer_publication_requires_flag(cli, monkeypatch, tmp_path):
    published = []
    monkeypatch.setattr(cli, "call", lambda *args, **kwargs: (200, {"contribution": {"id": 50}}))
    monkeypatch.setattr(cli, "github_pr", lambda cid, publish: published.append((cid, publish)))
    file = tmp_path / "answer.json"
    file.write_text("{}")
    cli.main(["answer", "lease", str(file)])
    assert not published
    cli.main(["answer", "lease", str(file), "--github"])
    assert published == [(50, True)]
