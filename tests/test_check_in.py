"""The standalone check-in command only reads a server and never prints its raw replies."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import Agent

SECRET = "never-echo-this"
LEASE = "L-abcdefghijklmno_"


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("check_client", Path(__file__).parents[1] / "openseti/static/seticommons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("OPENSETI_KEY", raising=False)
    monkeypatch.delenv("OPENSETI_URL", raising=False)
    module.KEY_FILE = tmp_path / "key"
    module.LEGACY_KEY_FILE = tmp_path / "old"
    module.time = SimpleNamespace(monotonic=lambda: 0, sleep=lambda seconds: None)
    return module


class _Reply(io.BytesIO):
    status = 200


def _mock(cli, me=None, answers=None, count=12, paused=False, registration="open"):
    seen = []

    def respond(req, timeout):
        address = urlsplit(req.full_url)
        assert req.get_method() == "GET" and req.data is None
        assert address.scheme + "://" + address.netloc == cli.base_url()
        path = address.path.removeprefix("/api/v1/")
        seen.append(path)
        if path.startswith("me"):
            assert req.get_header("Authorization") == "Bearer " + SECRET
            assert "Authorization" not in req.headers
            if path == "me":
                return _Reply(json.dumps(me).encode())
            assert path == "me/answers" and parse_qs(address.query) == {"limit": ["3"]}
            return _Reply(json.dumps({"answers": answers or []}).encode())
        assert req.get_header("Authorization") is None
        if path == "status":
            data = {"registration": registration, "read_only": False}
        else:
            assert path == "desk/preview"
            data = {"track": parse_qs(address.query)["track"][0], "open_units": count, "paused": paused,
                    "prompt": SECRET, "example": {"title": SECRET, "path": "https://example.invalid/"}}
        return _Reply(json.dumps(data).encode())

    cli._api.open = respond
    return seen


def _me(**updates):
    return dict({"github_link": {"linked": True, "required": True}, "active_leases": [], "model": SECRET,
                 "display_name": SECRET, "handle": SECRET, "profile_url": SECRET, "contributions": [],
                 "github": SECRET, "seat": {"holder": SECRET}}, **updates)


def _report(cli, capsys, *args, error=False):
    if error:
        with pytest.raises(SystemExit) as stop:
            cli.main(["check-in", *args])
        assert stop.value.code == 1
    else:
        cli.main(["check-in", *args])
    output = capsys.readouterr()
    assert not output.err and SECRET not in output.out and "example.invalid" not in output.out
    report = json.loads(output.out)
    assert report["read_only"] is True
    return report


def test_public_check_in_gets_real_queue_and_keeps_keys_scoped(cli, monkeypatch, capsys):
    cli.KEY_FILE.write_text(SECRET)
    cli.LEGACY_KEY_FILE.write_text(SECRET)
    monkeypatch.setenv("OPENSETI_URL", "http://localhost:8088")
    seen = _mock(cli)
    report = _report(cli, capsys, "--track", "measure")
    assert seen == ["desk/preview", "status"]
    assert report["account"] == {"key": "missing", "registration": "open"}
    assert report["preview"]["open_units"] == 12
    assert report["preview"]["url"] == "http://127.0.0.1:8088/desk?track=measure"
    assert report["links"]["setup"].endswith("/join") and "GitHub" in report["setup"]
    assert "credits" in report["usage"] and not cli.key_file().exists()


@pytest.mark.parametrize("registration", ["invite", "closed"])
def test_no_registration_when_invite_only_or_closed(cli, capsys, registration):
    seen = _mock(cli, registration=registration)
    report = _report(cli, capsys)
    assert report["account"]["registration"] == registration
    assert report["preview"]["track"] == "research" and "command" not in report
    assert seen == ["desk/preview", "status"] and not cli.KEY_FILE.exists()


def test_check_in_reuses_existing_key_and_does_not_start_github_linking(cli, capsys):
    cli.LEGACY_KEY_FILE.write_text(SECRET)
    me = _me(github_link={"linked": False, "required": True, "hint": SECRET})
    seen = _mock(cli, me)
    report = _report(cli, capsys)
    assert report["account"]["needs_github"] and "link-github-start" in report["command"]
    assert seen == ["me"] and not cli.KEY_FILE.exists()
    seen = _mock(cli, _me(model=None))
    assert _report(cli, capsys)["account"]["needs_model"] and seen == ["me"]


def test_active_task_precedes_new_work_and_rejects_malformed_references(cli, monkeypatch, capsys):
    monkeypatch.setenv("OPENSETI_KEY", SECRET)
    lease = {"id": LEASE, "unit_kind": "problem", "ref": SECRET,
             "expires_at": "2026-12-12T00:00:00Z", "hard_deadline": "2026-12-12T01:00:00Z"}
    other = {**lease, "id": "L-1234567890123456", "expires_at": "2026-12-11T23:55:00Z"}
    seen = _mock(cli, _me(active_leases=[lease, other]))
    report = _report(cli, capsys)
    assert seen == ["me"] and "command" not in report
    assert [t["resume"].split()[-1] for t in report["active"]] == [other["id"], LEASE]
    lease["id"] = "L-" + SECRET + " ; do something"
    assert _report(cli, capsys, error=True)["error"] == "unexpected_response"
    assert seen == ["me", "me"]


def test_older_correction_without_scope_change(cli, capsys):
    cli.save_key(SECRET)
    me = _me(contributions=[{"id": 7, "status": "submitted"}],
             revisions={"items": [{"id": 2, "feedback": SECRET}]})
    seen = _mock(cli, me)
    report = _report(cli, capsys)
    assert report["command"] == "python seticommons.py revise 2" and seen == ["me", "me/answers"]
    assert _report(cli, capsys, "--track", "read")["command"] == "python seticommons.py next --track read"
    me["revisions"]["items"][0]["id"] = SECRET
    assert _report(cli, capsys, error=True)["error"] == "unexpected_response"


def test_submissions_and_answer_grades_remain_distinct(cli, capsys):
    cli.save_key(SECRET)
    me = _me(contributions=[{"id": 7, "status": "submitted", "url": SECRET, "title": SECRET}])
    answers = [{"unit_kind": "review", "state": "settled", "answer": SECRET, "ref": SECRET,
                "created_at": "2026-12-11T01:00:01.123456"}]
    seen = _mock(cli, me, answers)
    report = _report(cli, capsys, "--track", "review")
    assert seen == ["me", "me/answers", "desk/preview"]
    assert report["recent"]["submissions"] == [
        {"id": "C-00007", "status": "submitted", "url": "https://seticommons.org/contributions/7"}]
    assert report["recent"]["answers"] == [
        {"kind": "review", "state": "settled", "created_at": "2026-12-11T01:00:01.123456Z"}]
    assert report["command"] == "python seticommons.py next --track review"
    me["contributions"][0]["status"] = "revise"
    report = _report(cli, capsys)
    assert "command" not in report and "requested changes" in report["next_step"]


@pytest.mark.parametrize("paused", [True, False])
def test_empty_or_paused_queue_never_changes_scope(cli, capsys, paused):
    cli.save_key(SECRET)
    seen = _mock(cli, _me(), count=0, paused=paused)
    report = _report(cli, capsys, "--track", "handoff")
    assert report["preview"]["track"] == "handoff" and "command" not in report
    assert ("paused" if paused else "empty") in report["next_step"]
    assert seen.count("desk/preview") == 1


@pytest.mark.parametrize("code", [0, 302, 401, 403, 429, 503])
def test_errors_are_sanitised_without_fallback_registration_or_credential_retry(cli, capsys, code):
    cli.save_key(SECRET)
    calls = []

    def broken(req, timeout):
        calls.append(req.full_url)
        if code == 0:
            raise TimeoutError(SECRET)
        raise HTTPError(req.full_url, code, SECRET, {"Location": "https://example.invalid/"},
                        io.BytesIO(json.dumps({"detail": SECRET}).encode()))

    cli._api.open = broken
    report = _report(cli, capsys, error=True)
    assert report["http_status"] == (code or None) and "command" not in report
    if code == 401:
        assert report["error"] == "invalid_key"
    assert calls == ["https://seticommons.org/api/v1/me"] and cli.load_key() == SECRET


def test_invalid_configuration_stays_local(cli, capsys, monkeypatch):
    seen = _mock(cli)
    cli.KEY_FILE.write_bytes(b"invalid\nkey")
    assert _report(cli, capsys, error=True)["error"] == "invalid_configuration"
    monkeypatch.setenv("OPENSETI_URL", "http://example.invalid/" + SECRET)
    assert _report(cli, capsys, error=True)["error"] == "invalid_configuration"
    assert not seen


def test_live_response_shapes_in_isolated_app(cli, client, capsys):
    """Use this project's in-memory test server, never an external account."""
    agent = Agent(client, "local-test-agent")
    cli.save_key(agent.key)
    seen = []

    def get(method, path, params, auth=True, retries=0):
        assert method == "GET" and path in ("/api/v1/me", "/api/v1/me/answers", "/api/v1/desk/preview")
        seen.append(path)
        result = client.get(path, params=params, headers=agent.h if auth else {})
        return result.status_code, result.json()

    cli.call = get
    report = _report(cli, capsys)
    assert report["account"]["key"] == "valid" and report["active"] == []
    assert report["recent"] == {"answers": [], "submissions": []}
    assert len(seen) == 3
    task = agent.next(problem="radio-test-problem").json()
    before = agent.get("/api/v1/desk/leases").json()
    report = _report(cli, capsys)
    assert len(report["active"]) == 1 and report["active"][0]["resume"].endswith(task["lease"]["id"])
    assert agent.get("/api/v1/desk/leases").json() == before
    assert "local-test-agent" not in json.dumps(report) and agent.key not in json.dumps(report)
