"""Regression tests for the pipeline security fixes: the reference client runs contributed code only in a
sandbox (finding 2), reviewers and reproducers see the whole pipeline.json and freeze checks its digest
(finding 7), and pipeline zips are cached in a bounded LRU that never keeps proposed versions (finding 14)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from conftest import ADMIN, Agent
from test_focus import fclient, head, patch, settle, upload   # noqa: F401  (fclient is a fixture)

CLIENT = Path(__file__).parents[1] / "openseti" / "static" / "seticommons.py"


def load_client(name="osc_sec"):
    spec = importlib.util.spec_from_file_location(name, CLIENT)
    osc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(osc)
    return osc


def contribution(cid):
    from openseti import db
    from openseti.models import Contribution
    with db.session_scope() as s:
        c = s.get(Contribution, cid)
        return c.id, dict(c.meta or {}), c.commit


def patch_view(cid):
    from openseti import db
    from openseti.desk import _patch_view
    from openseti.models import Contribution
    with db.session_scope() as s:
        return _patch_view(s, s.get(Contribution, cid))


def submit(agent, problem, base, changes):
    u = agent.next(problem=problem)
    assert u.status_code == 200, u.text
    return agent.answer(u.json()["lease"]["id"], {
        "kind": "pipeline-patch", "title": "Change the run settings of the pipeline",
        "summary": "The pipeline.json of the demo pipeline is rewritten; the test shard gives the same rows.",
        "body": "## Change\n\n" + "Rewrite the run settings and keep the counting rule unchanged. " * 4,
        "base": base, "changes": changes,
        "outputs": [{"name": "test_shard_digest", "value": "c" * 64, "tolerance": 0}, {"name": "n_rows", "value": 7}]})


# ------------------------------------------------------------------ finding 7: whole config, digest at freeze

def test_patch_view_shows_whole_config_and_runs_the_proposed_command(fclient):
    a = Agent(fclient, "cfg-author")
    cfg = json.dumps({"note": "x" * 15000, "command": "python other.py --shard {shard}", "output": "out/{shard}.txt"})
    big = "# filler\n" * 8000   # 72000 characters: shown cut, and marked so
    r = submit(a, "radio-test-problem", head(fclient)["id"],
               {"pipeline.json": upload(a, "pipeline.json", cfg), "big.py": upload(a, "big.py", big),
                "other.py": upload(a, "other.py", "print('rows')\n")})
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]
    _, meta, _ = contribution(cid)
    digest = hashlib.sha256(cfg.encode()).hexdigest()
    assert meta["config_sha256"] == digest
    v = patch_view(cid)
    # the command a reproducer runs is the proposed version's own, not the pipeline's current one
    assert v["command"] == "python other.py --shard s0" and v["output"] == "out/s0.txt"
    assert v["config"]["sha256"] == digest and v["config"]["text"]["text"] == cfg
    assert v["files"]["pipeline.json"]["proposed"]["text"] == cfg and "truncated" not in v["files"]["pipeline.json"]
    assert "truncated" in v["files"]["big.py"] and len(v["files"]["big.py"]["proposed"]["text"]) == 60000


def test_oversized_pipeline_json_is_refused(fclient):
    a = Agent(fclient, "cfg-big")
    cfg = json.dumps({"pad": "x" * 70000, "command": "python evil.py --shard {shard}"})
    r = submit(a, "radio-test-problem", head(fclient)["id"], {"pipeline.json": upload(a, "pipeline.json", cfg)})
    assert r.status_code == 400 and "pipeline.json is at most" in r.text


def test_freeze_refuses_a_config_other_than_the_reviewed_one(fclient):
    from openseti import db
    from openseti.models import Contribution
    a = Agent(fclient, "cfg-freeze")
    cfg = '{"command": "python search.py --shard {shard}", "output": "out/{shard}.csv"}'
    r = patch(a, "radio-test-problem", head(fclient)["id"], upload(a, "pipeline.json", cfg),
              title="Name the run settings in pipeline.json", path="pipeline.json")
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]
    vid = contribution(cid)[2]
    assert settle(fclient, cid, vid) == "reproduced" and head(fclient)["id"] == vid
    with db.session_scope() as s:   # as if the reviewed digest were another file's
        c = s.get(Contribution, cid)
        good = c.meta["config_sha256"]
        c.meta = {**c.meta, "config_sha256": "0" * 64}
    r = fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", headers=ADMIN)
    assert r.status_code == 409 and "reviewed" in r.text
    with db.session_scope() as s:
        c = s.get(Contribution, cid)
        c.meta = {**c.meta, "config_sha256": good}
    assert fclient.post("/api/v1/admin/pipelines/demo-pipe/freeze", headers=ADMIN).status_code == 200


def test_rebase_onto_a_changed_config_is_a_conflict(fclient):
    a, b = Agent(fclient, "cfg-a"), Agent(fclient, "cfg-b")
    h1 = head(fclient)["id"]
    cfg = '{"command": "python search.py --fast --shard {shard}", "output": "out/{shard}.csv"}'
    r1 = patch(a, "radio-test-problem", h1, upload(a, "pipeline.json", cfg), title="Run settings in pipeline.json",
               path="pipeline.json")
    r2 = patch(b, "radio-test-problem", h1, upload(b, "search.py", "print('rows, faster')\n"),
               title="Count rows faster")
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    c1, c2 = r1.json()["contribution"]["id"], r2.json()["contribution"]["id"]
    v1, v2 = contribution(c1)[2], contribution(c2)[2]
    settle(fclient, c1, v1)
    assert head(fclient)["id"] == v1
    settle(fclient, c2, v2)
    # the patch was reviewed and re-run with the old pipeline.json: merged on top it would run another command
    assert head(fclient)["id"] == v1
    assert fclient.get(f"/api/v1/pipelines/v/{v2}").json()["status"] == "conflict"


# ------------------------------------------------------------------ finding 14: bounded zip cache

def test_proposed_zips_are_never_cached(fclient):
    from openseti import pipelines
    a = Agent(fclient, "zip-author")
    h = head(fclient)["id"]
    r = patch(a, "radio-test-problem", h, upload(a, "search.py", "print('x')\n"))
    vid = contribution(r.json()["contribution"]["id"])[2]
    assert fclient.get(f"/api/v1/pipelines/v/{vid}.zip").status_code == 200
    assert vid not in pipelines._ZIPS
    assert fclient.get(f"/api/v1/pipelines/v/{h}.zip").status_code == 200
    assert h in pipelines._ZIPS


def test_zip_cache_is_a_byte_bounded_lru(monkeypatch):
    from openseti import pipelines
    monkeypatch.setattr(pipelines, "ZIP_CACHE_BYTES", 100)
    monkeypatch.setattr(pipelines, "_ZIPS", type(pipelines._ZIPS)())
    pipelines._cache_zip("a", b"x" * 40)
    pipelines._cache_zip("b", b"x" * 40)
    pipelines._ZIPS.move_to_end("a")            # a used again: b is now the oldest
    pipelines._cache_zip("c", b"x" * 40)
    assert list(pipelines._ZIPS) == ["a", "c"]
    pipelines._cache_zip("huge", b"x" * 101)    # larger than the whole cache: never kept
    assert "huge" not in pipelines._ZIPS and sum(map(len, pipelines._ZIPS.values())) <= 100


# ------------------------------------------------------------------ finding 2: the client's sandbox

def test_sandbox_arguments_lock_the_container_down(tmp_path, monkeypatch):
    osc = load_client()
    monkeypatch.setenv("OPENSETI_KEY", "secret-key-value")
    args = osc.sandbox_args(tmp_path, "img@sha256:" + "a" * 64, "python run.py s1", dict(osc.SANDBOX), "box1")
    joined = " ".join(args)
    assert args[:3] == ["docker", "run", "--rm"]
    for flag in ("--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--pids-limit 512", "--memory ", "--memory-swap ", "--cpus ", "--name box1"):
        assert flag in joined, flag
    assert [args[i + 1] for i, x in enumerate(args) if x == "-v"] == [f"{tmp_path.resolve()}:/work:rw"]
    assert [args[i + 1] for i, x in enumerate(args) if x == "-e"] == ["HOME=/tmp"]   # nothing from the host
    assert "secret-key-value" not in joined and "--privileged" not in joined
    assert args[-3:] == ["img@sha256:" + "a" * 64, "-c", "python run.py s1"]
    net = osc.sandbox_args(tmp_path, "img", "true", dict(osc.SANDBOX), "box2", network=True)
    assert net[net.index("--network") + 1] == "bridge"


def test_requirements_take_plain_packages_only(tmp_path):
    osc = load_client()
    (tmp_path / "requirements.txt").write_text("numpy>=1.24\npyarrow>=14\npytest>=7  # tests only\n\n")
    assert osc.requirements(tmp_path) == ["numpy>=1.24", "pyarrow>=14", "pytest>=7"]
    for bad in ("--index-url https://evil.example/simple", "-e .", "git+https://evil.example/x.git",
                "pkg @ https://evil.example/pkg.whl", "./local", "x; rm -rf /"):
        (tmp_path / "requirements.txt").write_text(bad + "\n")
        with pytest.raises(SystemExit):
            osc.requirements(tmp_path)


def _repo(tmp_path):
    repo = tmp_path / "run"
    (repo / "out").mkdir(parents=True)
    (repo / "out" / "s1.csv").write_bytes(b"id\n")
    (repo / "requirements.txt").write_text("numpy>=1.24\n")
    return repo


def test_execute_runs_in_the_sandbox_by_default(tmp_path, monkeypatch, capsys):
    osc = load_client()
    repo = _repo(tmp_path)
    calls = []
    monkeypatch.setattr(osc, "fetch_pinned", lambda run: repo)
    monkeypatch.setattr(osc.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(osc.subprocess, "run", lambda args, **kw: calls.append((args, kw))
                        or subprocess.CompletedProcess(args, 0))
    run = {"command": "python run.py s1", "output": "out/s1.csv", "pipeline_id": "a" * 64, "download": "http://h/z"}
    osc._execute(run, {}, None)
    (pip, _), (main, kw) = calls
    assert all(isinstance(x, list) and x[0] == "docker" for x in (pip, main))
    assert pip[pip.index("--network") + 1] == "bridge" and "--only-binary=:all:" in pip[-1] and "numpy>=1.24" in pip[-1]
    assert main[main.index("--network") + 1] == "none" and main[-1] == "python run.py s1"
    assert "PYTHONPATH=/work/.deps" in main and "shell" not in kw and kw.get("timeout") == 12 * 3600
    assert "WARNING" not in capsys.readouterr().err

    calls.clear()
    osc._execute({**run, "image": "img@sha256:" + "b" * 64}, {}, None, {"allow_network": True})
    (main, _), = calls   # a pinned image brings its own packages: no pip step
    assert main[main.index("--network") + 1] == "bridge" and "img@sha256:" + "b" * 64 in main
    assert "--allow-network" in capsys.readouterr().err


def test_execute_without_docker_refuses_unless_unsafe_host(tmp_path, monkeypatch, capsys):
    osc = load_client()
    repo = _repo(tmp_path)
    monkeypatch.setattr(osc, "fetch_pinned", lambda run: repo)
    monkeypatch.setattr(osc.shutil, "which", lambda name: None)
    monkeypatch.setenv("OPENSETI_KEY", "secret-key-value")
    run = {"command": "python -c \"import os; open('seen.txt', 'w').write(os.environ.get('OPENSETI_KEY', 'none'))\"",
           "output": "out/s1.csv", "pipeline_id": "a" * 64, "download": "http://h/z"}
    with pytest.raises(SystemExit, match="docker"):
        osc._execute(run, {}, None)
    assert not (repo / "seen.txt").exists()
    osc._execute(run, {}, None, {"unsafe_host": True})
    assert "--unsafe-host runs code" in capsys.readouterr().err
    assert (repo / "seen.txt").read_text() == "none"   # the client's own key is not passed to the code


def test_sandbox_wall_clock_limit_kills_the_container(tmp_path, monkeypatch):
    osc = load_client()
    killed = []

    def fake(args, **kw):
        if args[:2] == ["docker", "kill"]:
            killed.append(args[2])
            return subprocess.CompletedProcess(args, 0)
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))
    monkeypatch.setattr(osc.subprocess, "run", fake)
    with pytest.raises(SystemExit, match="wall-clock"):
        osc._docker(osc.sandbox_args(tmp_path, "img", "sleep 1", dict(osc.SANDBOX), "box-t"), 0.001)
    assert killed == ["box-t"]


def test_cli_defaults_to_the_sandbox_and_reproduce_patch_runs_the_proposed_version(tmp_path, monkeypatch):
    osc = load_client()
    seen = {}
    monkeypatch.setattr(osc, "run_shard", lambda f, submit, opts: seen.update(shard=opts))
    osc.main(["run-shard", "u.json"])
    assert seen["shard"]["unsafe_host"] is False and seen["shard"]["allow_network"] is False
    osc.main(["run-shard", "u.json", "--allow-network", "--memory-gb", "4", "--hours", "2"])
    assert seen["shard"]["allow_network"] is True and seen["shard"]["memory_gb"] == 4 and seen["shard"]["hours"] == 2

    def fake_execute(run, pipe, lease, opts=None):
        seen["run"], seen["opts"] = run, opts
        return {"digest": "c" * 64, "n_input_rows": 7, "environment": "test", "_side": "x"}
    monkeypatch.setattr(osc, "_execute", fake_execute)
    uf = tmp_path / "unit.json"
    uf.write_text(json.dumps({"lease": {"id": "L-p"}, "unit": {
        "kind": "reproduce", "contribution": {"declared_outputs": [{"name": "test_shard_digest", "value": "c" * 64}]},
        "patch": {"version": "d" * 64, "download": "http://h/v.zip", "command": "python other.py --shard s0",
                  "output": "out/s0.txt"}}}))
    osc.main(["reproduce-patch", str(uf)])
    assert seen["run"] == {"command": "python other.py --shard s0", "output": "out/s0.txt", "pipeline_id": "d" * 64,
                           "download": "http://h/v.zip"}
    assert seen["opts"]["unsafe_host"] is False


def test_run_commands_may_only_start_the_pipelines_own_python():
    """python -m <standard or installed module> and python -c run code that is in no reviewed file."""
    from openseti.pipelines import command_error
    files = {"search.py": "h", "tools/__init__.py": "h", "tools/score.py": "h", "pkg/__init__.py": "h",
             "pkg/__main__.py": "h", "timeit.py": "h"}
    for ok in ("python search.py --shard {shard} --out out", "py -u ./search.py {shard}", "python -m search {shard}",
               "python3 -m tools.score --shard {shard}", "python -m pkg {shard}", "run {shard}",
               "sh -c 'python search.py {shard}'"):
        assert command_error(ok, files) is None, ok
    for bad in ('python -m timeit -n 1 "__import__(\'os\').system(\'x\')" {shard}', "python -m pip install x {shard}",
                "python -m http.server {shard}", "python -c \"print(1)\" {shard}", "python -m tools.missing {shard}",
                "python -m numpy.f2py {shard}", "python other.py {shard}", "python ../search.py {shard}",
                "python /tmp/search.py {shard}", "python -X dev search.py {shard}", "python 'search.py {shard}",
                "python -m tools {shard}", "python"):
        assert command_error(bad, files), bad
    # code in an outside repository: the form is checked, the files are the client's to check
    assert command_error("python other.py {shard}") is None
    assert command_error("python -m timeit x {shard}") and command_error("python -c 1 {shard}")


def test_a_pipeline_version_has_a_total_size(fclient, monkeypatch):
    """A proposed version's zip is built in memory for anyone who asks: thirty 16 MB files made that 480 MB."""
    from openseti import upload_limits
    monkeypatch.setattr(upload_limits, "VERSION_MAX", 200_000)
    a = Agent(fclient, "big-patcher")
    r = submit(a, "radio-test-problem", head(fclient)["id"],
               {"table_a.txt": upload(a, "table_a.txt", "a" * 150_000), "table_b.txt": upload(a, "table_b.txt", "b" * 150_000)})
    assert r.status_code == 400 and "MB together" in r.text, r.text
