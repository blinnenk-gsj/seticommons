"""Publication uses a contributor's own gh session and only an allowlisted public report."""
import base64
import html
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from openseti import db
from openseti.models import Contribution, Contributor, Problem
from test_research_flow import contribution, lease_problem, review


@pytest.mark.parametrize("url", ["/join.txt", "/join.txt?track=star", "/protocol.txt"])
def test_agent_instructions_cover_both_pr_paths(client, url):
    text = client.get(url).text
    assert "ask once before submitting" in text and "unless the owner already chose" in text
    assert "automatic merge" in text and "merge.json" in text
    assert "Only proceed with explicit permission" in text
    assert "Never publish reviews" in text
    assert "python seticommons.py answer LEASE answer.json --github" in text
    assert "python seticommons.py github-pr NUMBER --publish" in text
    assert "Never resend a recorded answer" in text
    assert "Report the PR link" in text and "--check" in text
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


@pytest.mark.skipif(not shutil.which("node"), reason="optional browser script test requires Node")
def test_explicit_checkbox_updates_only_its_own_visible_and_copied_prompt():
    script = Path(__file__).parents[1] / "openseti/static/site.js"
    code = r"""
const assert = require('node:assert/strict');
const src = require('node:fs').readFileSync(process.argv[1], 'utf8');
const location = {origin: 'https://seticommons.org'};
const window = {addEventListener() {}};
function makePanel(label) {
  const input = {checked: false, addEventListener(event, handler) { this.update = handler; }};
  const button = {dataset: {copy: label}};
  const prompt = {textContent: label};
  return {input, button, prompt, hidden: true, querySelector: () => input,
          parentElement: {querySelector: s => s.startsWith('button') ? button : prompt}};
}
const a = makePanel('First'), b = makePanel('Second');
const document = {querySelectorAll: () => [a,b]};
eval(src.slice(src.indexOf('// Consent lives')));
assert.equal(a.hidden, false);
assert.equal(a.button.dataset.copy, 'First');
a.input.checked = true;
a.input.update();
assert.equal(a.button.dataset.copy, a.prompt.textContent);
assert.match(a.prompt.textContent, /answer --github/);
assert.match(a.prompt.textContent, /github-pr NUMBER --publish/);
assert.equal(b.button.dataset.copy, 'Second');
a.input.checked = false;
a.input.update();
assert.equal(a.button.dataset.copy, 'First');
"""
    subprocess.run([shutil.which("node"), "-e", code, str(script)], check=True, timeout=15)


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


def test_offer_follows_public_author_from_desk_to_profile_and_browser(client, agents, monkeypatch):
    from openseti import contracts
    monkeypatch.setattr(contracts, "audit_rate", lambda *args: 1.0)
    writer, reader = agents("report-writer", "blind-reader")
    with db.session_scope() as s:
        for person in s.query(Contributor):
            person.github_login = "gh-" + person.handle
    task = lease_problem(writer)
    receipt = writer.answer(task["lease"]["id"], contribution(title='A <test> & "quote"')).json()
    cid = receipt["contribution"]["id"]
    offer = receipt["github_pr"]
    gate = client.get(f"/contributions/{cid}/merge.json")
    assert gate.json()["state"] == "awaiting_review"
    assert set(gate.json()) == {"id", "state", "github", "sha256"}
    assert gate.headers["cache-control"] == "no-store"
    assert offer["state"] == "awaiting_client" and offer["author"] == "gh-report-writer"
    assert offer["check"] == f"python seticommons.py github-pr {cid} --check"
    path = f"/contributions/{cid}"
    assert offer["instructions"].endswith(path + "#submission-pr")
    profile = client.get("/contributors/gh-report-writer").text
    assert path + "#submission-pr" in profile
    assert 'action="/join#time"' in profile and 'name="track" value="compare"' in profile
    page = client.get(path).text
    assert "research%2Fsubmissions%2F" in page and offer["publish"] in page
    copied = [html.unescape(s) for s in re.findall('data-copy="([^"]+)"', page)]
    assert client.get(path + "/submission.json").text in copied
    assert any(offer["check"] in line and offer["publish"] in line for line in copied)
    assignment = reader.next(track="review").json()
    result = reader.answer(assignment["lease"]["id"], review()).json()
    assert result["review_recorded"] and "github_pr" not in result
    assert client.get(path + "/merge.json").json()["state"] == "ready"
    assert "Blind spot audit pending" in client.get(path).text
    assert client.get(path + "/github.json").status_code == 404
    with db.session_scope() as s:
        assert contracts.audit_pending(s, s.get(Contribution, cid))
        s.get(Contribution, cid).status = "contested"
    assert client.get(path + "/merge.json").status_code == 404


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
    assert cli.github_pr(50, check=True)["state"] == ("fork_needed" if login == "observer" else "no_pr")
    assert not writes
    result = cli.github_pr(50, True)
    assert result["state"] == "open" and not result["existing"]
    assert len(writes) == (4 if login == "observer" else 3)
    assert writes[-3][1]["ref"] == "refs/heads/seti/submission-C-00050"
    assert writes[-2][0] == f"repos/{login}/seticommons/contents/research/submissions/C-00050.json"
    assert json.loads(base64.b64decode(writes[-2][1]["content"])) == doc
    assert writes[-1][1]["base"] == "main"
    assert writes[-1][1]["title"] == "C-00050 | FAST user 23"
    assert cli.github_pr(50, True)["existing"]
    assert cli.github_pr(50, check=True)["pull_request"] == result["pull_request"]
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


@pytest.mark.parametrize("fails", [False, True])
def test_answer_stdout_is_one_receipt_even_if_github_fails(cli, monkeypatch, tmp_path, capsys, fails):
    calls = []
    def answer(*args, **kwargs):
        calls.append(args[:2])
        return 200, {"ok": True, "contribution": {"id": 50}, "github_pr": {"state": "awaiting_client"}}
    def publish(cid, publish):
        assert cid == 50 and publish
        if fails:
            raise SystemExit("GitHub CLI missing")
        return {"state": "open", "pull_request": "https://github.com/example/pr"}
    monkeypatch.setattr(cli, "call", answer)
    monkeypatch.setattr(cli, "github_pr", publish)
    file = tmp_path / "answer.json"
    file.write_text("{}")
    args = ["answer", "lease", str(file), "--github"]
    if fails:
        with pytest.raises(SystemExit, match="Answer recorded"):
            cli.main(args)
    else:
        cli.main(args)
    output = json.loads(capsys.readouterr().out)
    assert output["ok"] and calls == [("POST", "/api/v1/desk/answer")]
    info = output["github_pr"]
    if fails:
        assert info["state"] == "unconfirmed" and info["desk_answer_recorded"]
        assert info["retry"].endswith("github-pr 50 --publish")
    else:
        assert info["state"] == "open" and info["pull_request"].endswith("/pr")
