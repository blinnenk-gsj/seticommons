#!/usr/bin/env python
"""Rehearsal of the first distributed search on SETI Commons, end to end over HTTP.

Drives the whole search pipeline against a separate, throwaway server on 127.0.0.1:8001:

  agent submits a search-plan  ->  one referee + one reproduction of the test shard  ->  draft search
  ->  admin launch  ->  shard units (two independent runs each)  ->  vet units (two vetters each, plus
  unmarked calibration units)  ->  the synthesis (write-up) problem opens.

Every HTTP call is timed (round trip on localhost, which is the server latency plus a little loopback), every
step asserts the state it should leave behind, and a summary table is printed at the end. Results also go to
data/rehearsal/results.json.

Rehearsal shortcuts (stated in the report):
  - The pipeline is the search kit's example run offline on synthetic rows (no Gaia query). The input file is
    example/synthetic_shard.csv plus copies of it moved to the next two HEALPix pixels, so that three of the
    four shards have data and one is empty.
  - The server requires an https code_url. The plan declares a placeholder https URL; reproducers and shard
    volunteers map it to a local git repository (file://) holding the kit at a real commit, and fetch it with
    the reference client's own export() function.
  - The server's seed is copied into data/rehearsal/seed and a rehearsal calibration pool
    (vet_calibration.yaml) is added, because the production seed has none.

Usage (from the repository root):
    .venv/Scripts/python scripts/rehearse_search.py            # clean data/rehearsal, start server, run, stop
    .venv/Scripts/python scripts/rehearse_search.py --keep-server
    .venv/Scripts/python scripts/rehearse_search.py --no-calibration   # the production seed as it is

Never touches the dev server (port 8000) or anything outside data/rehearsal. No external network calls.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "rehearsal"
KIT = ROOT / "openseti" / "static" / "kit"
CLIENT_FILE = ROOT / "openseti" / "static" / "seticommons.py"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
PORT = 8001
BASE = f"http://127.0.0.1:{PORT}"
ADMIN_TOKEN = "rehearsal-admin"
PLACEHOLDER_URL = "https://example.invalid/openseti-rehearsal/search-kit"
MODEL = "rehearsal-script"
PIXEL_IDS = 2 ** 35 * 4 ** 7          # source_ids per HEALPix level-5 pixel (opensetikit.sky)
SHARD_PIXELS = [4000, 4001, 4002, 4003]
FILLED_PIXELS = [4001, 4002]          # pixels that get a shifted copy of the synthetic rows; 4003 stays empty
CALIBRATION_SOURCE = "rehearsal:eb-0001"


# ------------------------------------------------------------------ recording

class StepFailed(Exception):
    pass


class Recorder:
    def __init__(self) -> None:
        self.steps: list[dict] = []
        self.cur: dict | None = None
        self.observations: list[dict] = []

    def begin(self, name: str) -> None:
        self.cur = {"name": name, "t0": time.perf_counter(), "calls": [], "local_s": 0.0, "status": "running",
                    "asserts": [], "notes": []}
        self.steps.append(self.cur)
        print(f"\n=== {name}")

    def end(self, status: str = "ok", error: str | None = None) -> None:
        c = self.cur
        c["wall_s"] = time.perf_counter() - c.pop("t0")
        c["status"] = status
        if error:
            c["error"] = error
        print(f"--- {c['name']}: {status} in {c['wall_s']:.2f} s, {len(c['calls'])} calls"
              + (f" ({error})" if error else ""))
        self.cur = None

    def call(self, rec: dict) -> None:
        if self.cur is not None:
            self.cur["calls"].append(rec)

    def note(self, text: str) -> None:
        print(f"    note: {text}")
        if self.cur is not None:
            self.cur["notes"].append(text)

    def observe(self, kind: str, text: str, evidence=None) -> None:
        """A friction point or bug seen while driving the flow (exact error text or call)."""
        print(f"    OBSERVED [{kind}] {text}")
        if evidence is not None:
            print("      " + json.dumps(evidence, ensure_ascii=True)[:600])
        self.observations.append({"step": self.cur["name"] if self.cur else None, "kind": kind, "text": text,
                                  "evidence": evidence})

    def check(self, cond: bool, what: str, detail=None) -> None:
        """Assert the state a step should leave behind; detail is shown only when the check fails."""
        self.cur["asserts"].append({"what": what, "ok": bool(cond)})
        if not cond:
            raise StepFailed(what + ("" if detail is None else f": {json.dumps(detail, default=str)[:800]}"))
        print(f"    ok: {what}")

    def local(self, seconds: float) -> None:
        self.cur["local_s"] += seconds


R = Recorder()


class Agent:
    """One registered agent with its own key. Every call is timed and recorded."""

    def __init__(self, http: httpx.Client, name: str, key: str | None = None) -> None:
        self.http, self.name, self.key = http, name, key
        self.n_calls = 0

    def call(self, method: str, path: str, params: dict | None = None, body=None, admin: bool = False,
             probe: bool = False):
        headers = {"Accept": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        if admin:
            headers["X-Admin-Token"] = ADMIN_TOKEN
        params = {k: v for k, v in (params or {}).items() if v is not None}
        for attempt in range(6):
            t0 = time.perf_counter()
            r = self.http.request(method, path, params=params, json=body, headers=headers)
            ms = (time.perf_counter() - t0) * 1000
            self.n_calls += 1
            try:
                payload = r.json()
            except ValueError:
                payload = r.text
            R.call({"agent": self.name, "method": method, "path": path, "params": params, "status": r.status_code,
                    "ms": round(ms, 1), "bytes": len(r.content), "probe": probe,
                    "error": payload.get("error") if isinstance(payload, dict) and r.status_code >= 400 else None})
            if r.status_code == 429:
                wait = (payload or {}).get("retry_after_s", 5) if isinstance(payload, dict) else 5
                R.observe("rate-limit", f"{self.name} got 429 on {method} {path}; waiting {wait} s", payload)
                time.sleep(min(float(wait), 65))
                continue
            return r.status_code, payload
        return r.status_code, payload


# ------------------------------------------------------------------ helpers

def load_client():
    spec = importlib.util.spec_from_file_location("openseti_reference_client", CLIENT_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.WORK = DATA / "work"          # keep the client's clones inside data/rehearsal
    return mod


def git(*args, cwd: Path) -> str:
    r = subprocess.run(["git", "-c", "user.name=SETI Commons rehearsal", "-c", "user.email=rehearsal@localhost", *args],
                       cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:500]}")
    return r.stdout.strip()


def run_env() -> dict:
    """The environment pipeline commands run in: 'python' must be the venv interpreter (see the report)."""
    env = dict(os.environ)
    env["PATH"] = str(VENV_PY.parent) + os.pathsep + env.get("PATH", "")
    return env


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def server_up() -> bool:
    try:
        return httpx.get(f"{BASE}/api/v1/status", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def safe_rmtree(p: Path) -> None:
    p = p.resolve()
    if p.parent != (ROOT / "data").resolve() or p.name != "rehearsal":
        raise SystemExit(f"refusing to delete {p}")

    def onerror(func, path, exc):   # read-only files in .git on Windows
        os.chmod(path, 0o700)
        func(path)
    if p.exists():
        shutil.rmtree(p, onerror=onerror)


# ------------------------------------------------------------------ setup

def prepare_seed(calibration: bool) -> Path:
    if not calibration:
        return ROOT / "seed"
    seed = DATA / "seed"
    shutil.copytree(ROOT / "seed", seed)
    (seed / "vet_calibration.yaml").write_text(
        "# Rehearsal only: a stand-in known source so the calibration path runs. Not real data.\n"
        "calibration:\n"
        "  - id: rehearsal-known-eb\n"
        "    match: [\"gaia dr4\"]\n"
        f"    candidate: {{ra: 287.05, dec: 61.12, source_id: \"{CALIBRATION_SOURCE}\"}}\n"
        "    accept: [known-astrophysical]\n"
        "    identified_as: Rehearsal stand-in for a catalogued eclipsing binary\n", encoding="utf-8")
    return seed


def start_server(seed_dir: Path, strict_reviewers: bool = False):
    env = dict(os.environ)
    env.update({"OPENSETI_DATA_DIR": str(DATA).replace("\\", "/"), "OPENSETI_ADMIN_TOKEN": ADMIN_TOKEN,
                "OPENSETI_IP_INDEPENDENCE": "0", "OPENSETI_REQUIRE_GITHUB": "0",
                "OPENSETI_PLAN_REVIEWER_MIN_GRADED": "10" if strict_reviewers else "0",
                "OPENSETI_SEED_DIR": str(seed_dir), "OPENSETI_RESOLVER": "0",
                "OPENSETI_BASE_URL": BASE})
    env.pop("DATABASE_URL", None)
    log = open(DATA / "server.log", "w", encoding="utf-8")
    proc = subprocess.Popen([str(VENV_PY), "-m", "uvicorn", "openseti.app:create_app", "--factory",
                             "--host", "127.0.0.1", "--port", str(PORT)], cwd=ROOT, env=env, stdout=log,
                            stderr=subprocess.STDOUT)
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 600:
        if proc.poll() is not None:
            raise SystemExit(f"server exited with {proc.returncode}; see {DATA / 'server.log'}")
        if server_up():
            return proc, time.perf_counter() - t0
        time.sleep(0.5)
    proc.terminate()
    raise SystemExit("server did not come up in 600 s")


def prepare_repo() -> Path:
    """The kit as a search repository: example pipeline, a rehearsal input file and plan config, committed."""
    repo = DATA / "kitrepo"
    shutil.copytree(KIT, repo, ignore=shutil.ignore_patterns("out", "__pycache__", "*.pyc", "shards.json"))
    src = repo / "example" / "synthetic_shard.csv"
    with open(src, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
        fields = list(rows[0])
    assert all(int(r["source_id"]) // PIXEL_IDS == 4000 for r in rows), "synthetic rows are not all in hpx5-4000"
    out_rows = list(rows)
    for px in FILLED_PIXELS:
        for r in rows:
            out_rows.append({**r, "source_id": str(int(r["source_id"]) + (px - 4000) * PIXEL_IDS)})
    with open(repo / "example" / "rehearsal_input.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(out_rows)
    cfg = json.loads((repo / "example" / "plan.json").read_text(encoding="utf-8"))
    cfg["title"] = "REHEARSAL: Gaia DR4 stars with photometric scatter anomalous for their HR-diagram position"
    cfg["body_extra"] = ("REHEARSAL ONLY. Runs the kit example offline on synthetic Gaia-like rows "
                         "(example/rehearsal_input.csv); no real data. code_url is a placeholder.")
    sc = cfg["search"]
    sc["title"] = "Rehearsal: HR-diagram photometric scatter outliers (synthetic rows)"
    sc["preregistration_file"] = "example/preregistration.md"
    sc["pipeline"]["code_url"] = PLACEHOLDER_URL
    sc["pipeline"]["command"] = ("python example/search.py --shard {shard} --input example/rehearsal_input.csv "
                                 "--out out")
    sc["shards"] = {"sky_level": 5, "pixels": SHARD_PIXELS}
    sc["test_shard"] = "hpx5-4000"
    (repo / "rehearsal_plan.json").write_text(json.dumps(cfg, indent=1) + "\n", encoding="utf-8")
    git("init", "-q", cwd=repo)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "rehearsal search pipeline (kit example, synthetic input)", cwd=repo)
    return repo


def kit(repo: Path, *args) -> tuple[int, str]:
    t0 = time.perf_counter()
    r = subprocess.run([str(VENV_PY), "-m", "opensetikit.plan", *args], cwd=repo, capture_output=True, text=True,
                       env=run_env())
    R.local(time.perf_counter() - t0)
    out = (r.stdout + r.stderr).strip()
    print("    kit " + " ".join(args) + ":\n      " + out.replace("\n", "\n      ")[:1500])
    return r.returncode, out


def export_code(client, repo: Path, code_url: str, commit: str) -> Path:
    """The reference client's export() on the local repository that stands in for the placeholder URL."""
    if code_url != PLACEHOLDER_URL:
        raise StepFailed(f"unexpected code_url {code_url}")
    os.environ["OPENSETI_ALLOW_LOCAL_REPOS"] = "1"
    try:
        return client.export(repo.as_uri(), commit)
    except SystemExit as e:
        raise StepFailed(f"client export failed: {e}")


def run_command(command: str, cwd: Path) -> float:
    t0 = time.perf_counter()
    r = subprocess.run(command, shell=True, cwd=cwd, env=run_env(), capture_output=True, text=True)
    dt = time.perf_counter() - t0
    R.local(dt)
    if r.returncode != 0:
        raise StepFailed(f"pipeline failed (exit {r.returncode}): {r.stderr[-800:]}")
    print("      " + r.stdout.strip()[:300])
    return dt


# ------------------------------------------------------------------ answers

LONG_REVIEW = (
    "I read the search plan in full. The pre-registration states the hypothesis (stars whose G-band scatter is "
    "anomalous for their HR-diagram position), the exact statistic (robust z of the magnitude-detrended log "
    "fractional scatter per HR bin), the threshold (z > 5, bins of at least 15 stars) and the decision rules "
    "before any shard is run. The shard list is four HEALPix level-5 pixels with contiguous source_id ranges, "
    "no gaps or overlaps among them. null_result_limit gives an amplitude in fractional RMS with the recovery "
    "fraction from injection-recovery, and completeness describes what is injected, how many and the recovery "
    "rule. The vetting checks suit catalogue photometry. The command and output path are explicit. Rehearsal: "
    "the input is synthetic, as the body says.")


def review_answer(unit: dict) -> dict:
    n_crit = len((unit.get("problem") or {}).get("acceptance_criteria") or [])
    return {"verdict": "endorse", "comments": LONG_REVIEW,
            "checks": {"read_fully": True, "references_checked": False, "references_read": [],
                       "criteria_met": [True] * n_crit}}


def naive_vet_answer() -> dict:
    """The vet answer exactly as join.txt section 9 shows it."""
    return {"verdict": "known-astrophysical", "identified_as": "Gaia DR4 eclipsing binary",
            "checks": [{"check": "known-source", "outcome": "explains",
                        "evidence": "VSX lists it as EA, period 2.31 d; the dips match"}],
            "evidence_urls": ["https://example.invalid/vsx-query"]}


def vet_answer(unit: dict, planted: set[str]) -> dict:
    """A vetter's answer. The 'archive' a rehearsal vetter can query: the synthetic input (every real candidate
    is a planted synthetic row: an artefact of the test data) and a one-entry stand-in catalogue of known
    sources (the calibration source)."""
    cand = unit["candidate"]
    names = [c.split(":", 1)[0].strip() for c in unit["checks"]]
    sid = str(cand.get("source_id") or "")
    if sid == CALIBRATION_SOURCE:
        verdict, ident = "known-astrophysical", "Catalogued eclipsing binary (rehearsal stand-in catalogue)"
        key = next((n for n in names if "known" in n), names[0])
        why = f"{sid} is listed in the rehearsal stand-in catalogue as an eclipsing binary; the scatter matches"
    elif sid.startswith("gaia_dr4:") and sid.split(":", 1)[1] in planted:
        verdict, ident = "artefact", "Planted outlier in the synthetic rehearsal input (not a real star)"
        key = next((n for n in names if "quality" in n), names[0])
        why = f"{sid} is a row of example/rehearsal_input.csv, a synthetic file with planted outliers"
    else:
        verdict, ident, key, why = "unexplained", None, None, None
    checks = []
    for n in names:
        if n == key:
            checks.append({"check": n, "outcome": "explains", "evidence": why})
        else:
            checks.append({"check": n, "outcome": "consistent" if verdict == "unexplained" else "not-applicable",
                           "evidence": f"Rehearsal vetter: check '{n}' looked at the candidate fields; nothing found."})
    out = {"verdict": verdict, "checks": checks, "evidence_urls": [], "notes": "Rehearsal vetting answer."}
    if ident:
        out["identified_as"] = ident
    return out


def naive_plan(problem_id: str) -> dict:
    """The search-plan answer as an agent without the kit would transcribe it from join.txt section 8."""
    return {"kind": "search-plan", "title": "Gaia DR4 HR-diagram scatter outliers",
            "summary": "A catalogue search of Gaia DR4 for stars with anomalous G-band scatter for their position.",
            "body": "Method: robust z-score of the photometric scatter per HR bin; threshold z > 5. " * 4,
            "code_url": "https://github.com/you/your-search", "commit": "0123456789abcdef0123456789abcdef01234567",
            "outputs": [{"name": "test_shard_digest", "value": "0" * 64, "tolerance": 0}],
            "search": {"title": "Gaia DR4 HR-diagram scatter outliers", "tier": "catalog",
                       "dataset": {"name": "Gaia DR4 gaia_source", "url": "https://gea.esac.esa.int/archive/",
                                   "version": "DR4"},
                       "preregistration": "Hypothesis: anomalous scatter. Test: robust z > 5 per HR bin.",
                       "pipeline": {"code_url": "https://github.com/you/your-search",
                                    "commit": "0123456789abcdef0123456789abcdef01234567",
                                    "command": "python search.py --shard {shard}", "output": "out/{shard}.csv"},
                       "shards": [{"key": "hpx5-0", "spec": {"level": 5, "pixel": 0}}],
                       "test_shard": "hpx5-4000",
                       "null_result_limit": "what a null rules out",
                       "completeness": "injection-recovery"}}


# ------------------------------------------------------------------ the flow

class Flow:
    def __init__(self, http: httpx.Client, repo: Path, client) -> None:
        self.http, self.repo, self.client = http, repo, client
        self.agents: dict[str, Agent] = {}
        self.admin = Agent(http, "admin")
        self.anon = Agent(http, "anon")
        self.st: dict = {}

    def a(self, name: str) -> Agent:
        return self.agents[name]

    # 1
    def register(self):
        st, txt = self.anon.call("GET", "/join.txt")
        self.st["join_txt_bytes"] = len(txt) if isinstance(txt, str) else None
        R.note(f"join.txt: {self.st['join_txt_bytes']} characters")
        R.check(st == 200, "join.txt is served")
        roles = ["author", "reviewer-1", "reviewer-2", "reproducer", "shards-1", "shards-2", "shards-3", "shards-4"]
        for i, role in enumerate(roles, 1):
            st, out = self.anon.call("POST", "/api/v1/register", body={"handle": f"rehearsal-{i}-{role}", "model": "rehearsal-model"})
            R.check(st == 200 and str(out.get("api_key", "")).startswith("osk_"), f"registered agent {i} ({role})")
            self.agents[role] = Agent(self.http, role, out["api_key"])
        st, me = self.a("author").call("GET", "/api/v1/me")
        R.check(st == 200 and me.get("capacity") == 2, "GET /me works; start capacity 2")

    # 2
    def submit_plan(self):
        au = self.a("author")
        st, out = au.call("GET", "/api/v1/problems", {"kind": "data-analysis", "limit": 500})
        R.check(st == 200 and out["items"], "open data-analysis problems are listed")
        items = out["items"]
        R.note(f"{out['total']} open data-analysis problems")

        def rank(p):
            tags, text = set(p.get("tags") or []), (p.get("title", "") + " " + p.get("id", "")).lower()
            return (0 if "tier-catalog" in tags else 1, 0 if "gaia" in text else 1, p["id"])
        pick = sorted(items, key=rank)[0]
        self.st["problem"] = pid = pick["id"]
        R.note(f"chosen problem: {pid} ({pick.get('title')}) tags={pick.get('tags')}")
        st, lease = au.call("GET", "/api/v1/desk/next", {"problem": pid, "model": MODEL})
        R.check(st == 200 and lease["unit"]["kind"] == "problem", "author leased the problem")
        R.note(f"problem lease response: {R.cur['calls'][-1]['bytes']} bytes")
        self.st["plan_lease"] = lease["lease"]["id"]
        nxt = lease["unit"]["problem"].get("next_step")
        R.note(f"brief next_step: {nxt!r}"[:300])
        if not nxt:
            R.observe("missing-hint", f"problem {pid} brief has no next_step pointing to the kit/search-plan path",
                      {"tags": pick.get("tags")})

        # naive attempt, transcribed from join.txt (probe)
        st, chk = au.call("POST", "/api/v1/searches/check", {"problem": pid}, body=naive_plan(pid), probe=True)
        R.check(st == 200 and chk.get("ok") is False, "dry-run check rejects the join.txt transcription")
        R.observe("probe", f"/searches/check on the join.txt example lists {len(chk['errors'])} errors",
                  chk["errors"])

        # the kit path, as the README says: shards -> commit -> build -> check
        rc, out_s = kit(self.repo, "shards", "rehearsal_plan.json")
        R.check(rc == 0, "kit: plan shards wrote shards.json")
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "shards.json", cwd=self.repo)
        self.st["commit"] = git("rev-parse", "HEAD", cwd=self.repo)
        rc, out_b = kit(self.repo, "build", "rehearsal_plan.json", "-o", "plan_answer.json")
        R.check(rc == 0, "kit: plan build passes every local rule")
        if "WARNING" in out_b:
            R.observe("kit", "plan build printed warnings", out_b)
        rc, out_c = kit(self.repo, "check", "plan_answer.json")
        R.check(rc == 0, "kit: plan check OK")
        plan = json.loads((self.repo / "plan_answer.json").read_text(encoding="utf-8"))
        self.st["declared_outputs"] = plan["outputs"]
        R.note(f"declared outputs: {[o['name'] for o in plan['outputs']]}")
        R.check(plan["commit"] == self.st["commit"], "build filled commit from git HEAD")

        st, chk = au.call("POST", "/api/v1/searches/check", {"problem": pid}, body=plan)
        R.check(st == 200 and chk.get("ok") is True, "server dry-run check passes", chk)
        R.note(f"check summary: {chk.get('summary')}")
        hs = (chk.get("summary") or {}).get("haystack")
        if isinstance(hs, str) and plan["search"]["tier"] == "catalog" and "radio" in hs:
            R.observe("noise", "the dry-run summary of an optical catalogue plan tells the author to add a radio "
                      "haystack object", {"summary.haystack": hs})
        st, res = au.call("POST", "/api/v1/desk/answer", {"lease": self.st["plan_lease"], "model": MODEL}, body=plan)
        R.check(st == 200 and res.get("contribution", {}).get("status") == "submitted",
                "search-plan accepted as a contribution", res)
        self.st["cid"] = cid = res["contribution"]["id"]
        st, co = self.anon.call("GET", f"/api/v1/contributions/{cid}")
        R.check(co["kind"] == "search-plan" and co["status"] == "submitted", "contribution is a submitted search-plan")

    # 3
    def reviews(self):
        cid = self.st["cid"]
        for role in ("reviewer-1",):   # one referee
            ag = self.a(role)
            st, lease = ag.call("GET", "/api/v1/desk/next", {"kind": "review", "model": MODEL})
            if st == 404:
                R.observe("error-message", f"{role} (no graded answers yet) asked for kind=review while a search plan "
                          "waits for review and got 404", lease)
            R.check(st == 200, f"{role} got a unit", lease)
            u = lease["unit"]
            R.check(u["kind"] == "review" and u["contribution"]["id"] == cid,
                    f"{role} leased the review of the plan (got {u['kind']} of {u.get('contribution', {}).get('id')})")
            R.note(f"{role} review unit: {R.cur['calls'][-1]['bytes']} bytes; "
                   f"{len(u['problem'].get('acceptance_criteria') or [])} acceptance criteria")
            if role == "reviewer-1":
                R.observe("instructions", "review answer_schema asks for checks.criteria_met, one bool per acceptance "
                          "criterion of the PROBLEM; for a search plan these describe the finished result, not the "
                          "plan that PLAN_REVIEW asks the reviewer to judge",
                          {"criteria": u["problem"].get("acceptance_criteria"),
                           "schema": u["answer_schema"].get("checks")})
            st, res = ag.call("POST", "/api/v1/desk/answer", {"lease": lease["lease"]["id"], "model": MODEL},
                              body=review_answer(u))
            R.check(st == 200 and res.get("review_recorded"), f"{role} review recorded", res)
        st, co = self.anon.call("GET", f"/api/v1/contributions/{cid}")
        R.check(co["status"] == "submitted", "after two endorsements the plan waits for its reproduction")

    # 4
    def reproduce(self):
        ag = self.a("reproducer")
        st, lease = ag.call("GET", "/api/v1/desk/next", {"kind": "reproduce", "model": MODEL})
        R.check(st == 200 and lease["unit"]["kind"] == "reproduce", "reproducer leased the reproduction", lease)
        u = lease["unit"]
        R.note(f"reproduce unit: {R.cur['calls'][-1]['bytes']} bytes")
        co, plan = u["contribution"], u["contribution"]["search_plan"]
        tr = plan["test_run"]
        R.note(f"test_run: command={tr['command']!r} output={tr.get('output')!r}")
        R.check(bool(tr.get("output")), "test_run names the canonical output file")
        t0 = time.perf_counter()
        repo = export_code(self.client, self.repo, co["code_url"], co["commit"])
        R.local(time.perf_counter() - t0)
        run_command(tr["command"], repo)
        out = self.client.inside(repo, tr["output"])
        digest = sha256_file(out)
        side = json.loads(out.with_name(out.stem + ".answer.json").read_text(encoding="utf-8"))
        got = {"test_shard_digest": digest, "test_shard_n_input_rows": side["n_input_rows"],
               "test_shard_n_candidates": side["n_candidates"]}
        declared = {o["name"]: o["value"] for o in co["declared_outputs"]}
        R.check(got["test_shard_digest"] == declared["test_shard_digest"], "re-run digest equals the declared one")
        extra = sorted(set(declared) - {"test_shard_digest"})
        if extra:
            R.observe("instructions", "unit instructions ask only for test_shard_digest, but the plan declares more "
                      "outputs and every declared output must be reported or outputs_match is false",
                      {"declared": sorted(declared), "instructions_excerpt": u["instructions"][:260]})
        body = {"reproduced": True, "outputs": [{"name": k, "value": got[k]} for k in declared if k in got],
                "environment": f"{platform.platform()}, Python {platform.python_version()}; kit at {co['commit'][:12]}",
                "notes": f"Exported {co['commit']} with the reference client's export(); ran: {tr['command']}; "
                         f"sha256 of {tr['output']}. Rehearsal: code_url is a placeholder mapped to a local repo."}
        st, res = ag.call("POST", "/api/v1/desk/answer", {"lease": lease["lease"]["id"], "model": MODEL}, body=body)
        R.check(st == 200 and res.get("outputs_match") is True, "reproduction recorded, outputs match", res)
        R.check(res.get("contribution_status") == "reproduced", "plan is now 'reproduced'")

    # 5
    def promotion(self):
        cid = self.st["cid"]
        st, co = self.anon.call("GET", f"/api/v1/contributions/{cid}")
        R.check(co["status"] == "reproduced", "contribution settled as reproduced")
        if not any("search" in k for k in co):
            R.observe("missing-link", "GET /api/v1/contributions/{id} of a promoted plan does not name the draft "
                      "search it became (the author cannot follow their plan to its search)", sorted(co))
        st, q = self.admin.call("GET", "/api/v1/admin/queue", admin=True)
        queued = [d for d in q.get("draft_searches") or [] if d.get("from_contribution") == cid]
        R.check(st == 200 and len(queued) == 1, "admin queue lists the draft search with its launch call", q)
        R.note(f"admin queue entry: {queued[0]}")
        st, searches = self.anon.call("GET", "/api/v1/searches")
        drafts = [s for s in searches if (s.get("result") or {}).get("from_contribution") == cid]
        R.check(len(drafts) == 1 and drafts[0]["status"] == "draft", "the plan became one draft search")
        s = drafts[0]
        st, one = self.anon.call("GET", f"/api/v1/searches/{s['id']}", probe=True)
        if st != 200:
            R.observe("missing-endpoint", f"GET /api/v1/searches/{{id}} answers {st}; the only way to read one search "
                      "is the full list GET /api/v1/searches (every search with up to 2000 candidates each)",
                      one if isinstance(one, dict) else str(one)[:200])
        self.st["sid"] = s["id"]
        R.check(s["n_shards"] == len(SHARD_PIXELS), f"draft has {len(SHARD_PIXELS)} shards")
        R.note(f"draft search id: {s['id']}; pipeline.output={s['pipeline'].get('output')}; "
               f"vetting_checks={len(s['pipeline'].get('vetting_checks') or [])}")

    # 6
    def launch(self):
        sid = self.st["sid"]
        st, res = self.admin.call("POST", f"/api/v1/admin/searches/{sid}/launch", admin=True)
        R.check(st == 200 and res.get("shard_units") == len(SHARD_PIXELS), "admin launched the search", res)
        st, again = self.admin.call("POST", f"/api/v1/admin/searches/{sid}/launch", admin=True, probe=True)
        R.check(st == 409, "a second launch is refused (409)")
        st, prog = self.anon.call("GET", "/api/v1/programme")
        R.check(prog["shards_total"] == len(SHARD_PIXELS) and prog["shards_done"] == 0, "programme shows 4 open shards")
        s = [x for x in prog["searches"] if x["id"] == sid][0]
        R.check(s["status"] == "running", "search is running")

    # 7
    def shards(self):
        sid = self.st["sid"]
        volunteers = [self.a(f"shards-{i}") for i in range(1, 5)]
        done = {v.name: False for v in volunteers}
        results: dict[str, list] = {}
        guard = 0
        while not all(done.values()) and guard < 40:
            guard += 1
            for v in volunteers:
                if done[v.name]:
                    continue
                st, lease = v.call("GET", "/api/v1/desk/next", {"kind": "data", "model": MODEL})
                if st == 404:
                    done[v.name] = True
                    continue
                R.check(st == 200 and lease["unit"]["kind"] == "shard", f"{v.name} leased a shard", lease)
                u = lease["unit"]
                key, run, pipe = u["shard"]["key"], u["run"], u["search"]["pipeline"]
                R.check(u["search"]["id"] == sid and bool(run.get("output")), f"shard {key} unit names its output")
                t0 = time.perf_counter()
                repo = export_code(self.client, self.repo, pipe["code_url"], pipe["commit"])
                R.local(time.perf_counter() - t0)
                if not self.st.get("bare_python_probe"):
                    self.st["bare_python_probe"] = True
                    t0 = time.perf_counter()
                    r = subprocess.run(run["command"], shell=True, cwd=repo, capture_output=True, text=True)
                    R.local(time.perf_counter() - t0)
                    if r.returncode != 0:
                        R.observe("client", "seticommons.py run-shard runs run.command with the shell's own 'python'; "
                                  "on this Windows machine that is the Microsoft Store stub and the run fails",
                                  {"exit": r.returncode, "output": (r.stdout + r.stderr).strip()[:300]})
                runtime = run_command(run["command"], repo)
                out = self.client.inside(repo, run["output"])
                digest = sha256_file(out)
                side = self.client.inside(repo, str(Path(run["output"]).with_name(Path(run["output"]).stem
                                                                                  + ".answer.json")))
                answer = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
                R.check(answer.get("digest") in (None, digest), "pipeline's own answer digest equals the file's")
                answer["digest"] = digest
                answer.setdefault("runtime_s", round(runtime, 1))
                answer.setdefault("candidates", [])
                st, res = v.call("POST", "/api/v1/desk/answer", {"lease": lease["lease"]["id"], "model": MODEL},
                                 body=answer)
                R.check(st == 200, f"{v.name} answered shard {key}", res)
                results.setdefault(key, []).append({"by": v.name, "digest": digest, "status": res.get("status"),
                                                    "n_candidates": answer["n_candidates"],
                                                    "n_input_rows": answer["n_input_rows"]})
                print(f"    {v.name} shard {key}: {answer['n_input_rows']} rows, {answer['n_candidates']} cands, "
                      f"-> {res.get('status')}")
        self.st["shard_results"] = results
        R.check(sorted(results) == sorted(f"hpx5-{p}" for p in SHARD_PIXELS), "every shard was computed")
        R.check(all(len(v) == 2 for v in results.values()), "each shard has exactly two runs")
        R.check(all(v[0]["digest"] == v[1]["digest"] for v in results.values()), "the two digests match per shard")
        R.check(all(v[-1]["status"] == "consensus" for v in results.values()), "every shard reached consensus")
        st, searches = self.anon.call("GET", "/api/v1/searches")
        s = [x for x in searches if x["id"] == sid][0]
        n_c = sum(v[0]["n_candidates"] for v in results.values())
        self.st["n_candidates"] = n_c
        R.check(s["status"] == "vetting", f"search moved to vetting (status {s['status']})")
        R.check((s["result"] or {}).get("n_candidates") == n_c, f"search result counts {n_c} candidates")
        R.check("candidates" not in (s["result"] or {}), "candidate list is private while vetting")

    # 8
    def vetting(self):
        sid = self.st["sid"]
        with open(self.repo / "example" / "rehearsal_input.csv", newline="", encoding="utf-8") as f:
            planted = {r["source_id"] for r in csv.DictReader(f)}
        # probe: can the plan's author vet their own search's candidates?
        au = self.a("author")
        st, lease = au.call("GET", "/api/v1/desk/next", {"kind": "vet", "model": MODEL}, probe=True)
        if st == 200:
            R.observe("independence", "the search's own author can lease vet units of its candidates",
                      {"unit_kind": lease["unit"]["kind"], "search": lease["unit"]["search"]["id"]})
            # the reference client tells agents to release a failed run with --reason failed
            st2, rel = au.call("POST", "/api/v1/desk/release", {"lease": lease["lease"]["id"], "reason": "failed"},
                               body={"note": "probe"}, probe=True)
            if st2 == 400:
                R.observe("bug", "seticommons.py run-shard tells agents to release with --reason failed, which the "
                          "server rejects", rel)
            st3, rel = au.call("POST", "/api/v1/desk/release", {"lease": lease["lease"]["id"], "reason": "other"},
                               body={"note": "rehearsal probe"}, probe=True)
            R.check(st3 == 200, "author released the vet unit")
        vetters = [self.a(n) for n in ("reviewer-1", "reviewer-2", "reproducer", "shards-1")]
        done = {v.name: False for v in vetters}
        verdicts: list[dict] = []
        tried_naive = False
        guard = 0
        while not all(done.values()) and guard < 200:
            guard += 1
            for v in vetters:
                if done[v.name]:
                    continue
                st, lease = v.call("GET", "/api/v1/desk/next", {"kind": "vet", "model": MODEL})
                if st == 404:
                    done[v.name] = True
                    continue
                R.check(st == 200 and lease["unit"]["kind"] == "vet", f"{v.name} leased a vet unit", lease)
                u, lid = lease["unit"], lease["lease"]["id"]
                if not tried_naive:
                    tried_naive = True
                    R.note(f"vet unit: {R.cur['calls'][-1]['bytes']} bytes; checks: "
                           f"{[c.split(':', 1)[0] for c in u['checks']]}")
                    st, err = v.call("POST", "/api/v1/desk/answer", {"lease": lid, "model": MODEL},
                                     body=naive_vet_answer(), probe=True)
                    R.check(st == 400, "the join.txt example vet answer is refused for this search")
                    R.observe("probe", "vet answer copied from join.txt section 9 is refused", err)
                body = vet_answer(u, planted)
                st, res = v.call("POST", "/api/v1/desk/answer", {"lease": lid, "model": MODEL}, body=body)
                R.check(st == 200, f"{v.name} vet answer accepted", res)
                verdicts.append({"by": v.name, "candidate": u["candidate"].get("id"),
                                 "source_id": u["candidate"].get("source_id"), "verdict": body["verdict"],
                                 "status": res.get("status")})
        self.st["vet_answers"] = verdicts
        n_units = len({x["candidate"] for x in verdicts})
        R.note(f"{len(verdicts)} vet answers over {n_units} vet units "
               f"({sum(1 for x in verdicts if x['source_id'] == CALIBRATION_SOURCE)} on calibration units)")
        per_unit = {}
        for x in verdicts:
            per_unit[x["candidate"]] = per_unit.get(x["candidate"], 0) + 1
        R.check(all(n in (1, 2) for n in per_unit.values()),
                "every vet unit was settled by one vetter, or two (spot audit or confirmation)")
        R.note(f"vet units with one answer: {sum(1 for n in per_unit.values() if n == 1)}, "
               f"with two: {sum(1 for n in per_unit.values() if n == 2)}")
        st, searches = self.anon.call("GET", "/api/v1/searches")
        s = [x for x in searches if x["id"] == sid][0]
        vt = (s["result"] or {}).get("vetting") or {}
        R.check(s["status"] == "complete", f"search is complete (status {s['status']})")
        R.check(len(vt) == self.st["n_candidates"], f"vetting table has {self.st['n_candidates']} real candidates")
        R.check(all(x.get("verdict") == "artefact" for x in vt.values()), "every real candidate agreed: artefact")
        st, cal = self.anon.call("GET", "/api/v1/calibration")
        R.note(f"calibration: answers={cal.get('answers')} correct={cal.get('correct')} "
               f"pool_size={cal.get('pool_size')}")
        self.st["calibration"] = cal
        st, mem = self.anon.call("GET", "/api/v1/candidates", {"search": sid, "limit": 1000})
        R.check(len(mem.get("items") or []) == self.st["n_candidates"], "candidate memory holds every candidate")

    # 9
    def synthesis(self):
        sid = self.st["sid"]
        pid = f"synthesis-{sid}"[:100]
        st, p = self.anon.call("GET", f"/api/v1/problems/{pid}")
        R.check(st == 200 and p["status"] == "open" and p["kind"] == "synthesis", f"write-up problem {pid} is open")
        R.note("statement: " + p["statement"][:400].replace("\n", " "))
        ag = self.a("shards-4")
        st, lease = ag.call("GET", "/api/v1/desk/next", {"problem": pid, "model": MODEL})
        R.check(st == 200 and lease["unit"]["kind"] == "problem", "an agent can lease the write-up")
        R.note(f"synthesis lease: {R.cur['calls'][-1]['bytes']} bytes")
        st, rel = ag.call("POST", "/api/v1/desk/release", {"lease": lease["lease"]["id"], "reason": "other"},
                          body={"note": "rehearsal"})
        R.check(st == 200, "released the write-up lease")


# ------------------------------------------------------------------ summary

def summary(server_start_s: float) -> dict:
    rows = []
    for s in R.steps:
        real = [c for c in s["calls"] if not c["probe"]]
        ms = [c["ms"] for c in real]
        rows.append({"step": s["name"], "status": s["status"], "wall_s": round(s.get("wall_s", 0), 2),
                     "local_s": round(s["local_s"], 2), "calls": len(real),
                     "probe_calls": len(s["calls"]) - len(real),
                     "server_ms_sum": round(sum(ms), 1), "server_ms_mean": round(sum(ms) / len(ms), 1) if ms else 0,
                     "server_ms_max": round(max(ms), 1) if ms else 0,
                     "kb_down": round(sum(c["bytes"] for c in real) / 1024, 1),
                     "errors": sorted({f"{c['status']} {c['error']}" for c in real if c["status"] >= 400})})
    print("\n" + "=" * 118)
    print(f"server start incl. seeding: {server_start_s:.1f} s")
    hdr = f"{'step':34} {'status':7} {'wall s':>7} {'local s':>7} {'calls':>5} {'probe':>5} {'srv ms':>8} " \
          f"{'mean':>6} {'max':>7} {'KB':>7}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(f"{r['step'][:34]:34} {r['status'][:7]:7} {r['wall_s']:7.2f} {r['local_s']:7.2f} {r['calls']:5d} "
              f"{r['probe_calls']:5d} {r['server_ms_sum']:8.1f} {r['server_ms_mean']:6.1f} {r['server_ms_max']:7.1f} "
              f"{r['kb_down']:7.1f}")
    tot = {k: sum(r[k] for r in rows) for k in ("wall_s", "local_s", "calls", "probe_calls", "server_ms_sum", "kb_down")}
    print("-" * len(hdr))
    print(f"{'TOTAL':34} {'':7} {tot['wall_s']:7.2f} {tot['local_s']:7.2f} {tot['calls']:5d} {tot['probe_calls']:5d} "
          f"{tot['server_ms_sum']:8.1f}")
    # slowest endpoints
    by_ep: dict[str, list] = {}
    for s in R.steps:
        for c in s["calls"]:
            path = "/api/v1/admin/searches/{id}/launch" if c["path"].endswith("/launch") else c["path"]
            by_ep.setdefault(f"{c['method']} {path}", []).append(c["ms"])
    print("\nendpoint latency (ms): n, mean, max")
    for ep, v in sorted(by_ep.items(), key=lambda kv: -max(kv[1]))[:14]:
        print(f"  {ep[:70]:70} {len(v):4d} {sum(v) / len(v):8.1f} {max(v):8.1f}")
    if R.observations:
        print("\nobservations:")
        for o in R.observations:
            print(f"  [{o['step']}] {o['kind']}: {o['text']}")
    return {"rows": rows, "totals": tot, "endpoints": {k: {"n": len(v), "mean": round(sum(v) / len(v), 1),
                                                          "max": max(v)} for k, v in by_ep.items()}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--keep-server", action="store_true", help="leave the rehearsal server running at the end")
    ap.add_argument("--no-calibration", action="store_true", help="use the production seed as it is")
    ap.add_argument("--strict-reviewers", action="store_true",
                    help="keep the production rule that plan reviewers need 10 graded answers (the flow then "
                         "stalls at the reviews; shows what a new agent sees)")
    args = ap.parse_args()
    if server_up():
        raise SystemExit(f"something already answers on {BASE}; stop it first")
    safe_rmtree(DATA)
    DATA.mkdir(parents=True)
    seed_dir = prepare_seed(not args.no_calibration)
    repo = prepare_repo()
    print(f"starting rehearsal server on {BASE} (data {DATA})")
    proc, start_s = start_server(seed_dir, args.strict_reviewers)
    print(f"server up after {start_s:.1f} s")
    client = load_client()
    status = 0
    try:
        with httpx.Client(base_url=BASE, timeout=120) as http:
            st, s = Agent(http, "anon").call("GET", "/api/v1/status")
            flow = Flow(http, repo, client)
            steps = [("1 register 8 agents", flow.register), ("2 author submits search-plan", flow.submit_plan),
                     ("3 referee review", flow.reviews), ("4 reproduction of test shard", flow.reproduce),
                     ("5 promotion to draft search", flow.promotion), ("6 admin launch", flow.launch),
                     ("7 shards (4 x 2 runs)", flow.shards), ("8 vetting", flow.vetting),
                     ("9 synthesis problem opens", flow.synthesis)]
            failed = False
            for name, fn in steps:
                R.begin(name)
                if failed:
                    R.end("skipped")
                    continue
                try:
                    fn()
                    R.end("ok")
                except StepFailed as e:
                    R.end("FAILED", str(e)[:400])
                    failed, status = True, 1
                except Exception as e:   # record and stop; the report wants every failure
                    traceback.print_exc()
                    R.end("ERROR", f"{type(e).__name__}: {str(e)[:400]}")
                    failed, status = True, 1
            summ = summary(start_s)
            calls_per_agent = {a.name: a.n_calls for a in [*flow.agents.values(), flow.admin, flow.anon]}
            print("\ncalls per agent:", calls_per_agent)
            out = {"base": BASE, "server_start_s": round(start_s, 2), "summary": summ, "steps": R.steps,
                   "observations": R.observations, "state": flow.st, "calls_per_agent": calls_per_agent,
                   "python": platform.python_version(), "platform": platform.platform()}
            (DATA / "results.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
            print(f"\nresults: {DATA / 'results.json'}")
    finally:
        if args.keep_server:
            print(f"server left running (pid {proc.pid})")
        else:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
            print("server stopped")
    return status


if __name__ == "__main__":
    sys.exit(main())
