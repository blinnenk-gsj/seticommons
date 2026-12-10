"""Build, check and test a search-plan answer for SETI Commons.

How a pipeline receives its shard
---------------------------------
The command in the plan contains "{shard}"; it is replaced by the shard key (nothing else). The pipeline then
looks the key up with `shard_spec(key)`, which reads `shards.json` (written by `plan shards`, committed with the
code so every volunteer has it) from the working directory, or the file named in $OPENSETI_SHARDS. Sky keys made
by opensetikit.sky ("hpx5-1234") also decode without the file. The kit also sets $OPENSETI_SHARD to the key.

The pipeline writes its canonical output file and a shard answer JSON (canonical.shard_answer) to the paths in
the config ("canonical_path", "answer_path", with {shard} in them). `build` runs the test shard, re-hashes the
canonical file, and puts the digest into the plan's outputs as test_shard_digest.

Commands (run from the kit or repository root):

    python -m opensetikit.plan shards example/plan.json          # write shards.json; commit it
    python -m opensetikit.plan run    example/plan.json KEY      # run one shard, print the shard answer
    python -m opensetikit.plan build  example/plan.json -o plan_answer.json
    python -m opensetikit.plan check  plan_answer.json           # every rule the server applies, all at once
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import canonical, sky

TIERS = ("catalog", "timedomain", "raw")
SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,39}$")
_HTTPS = re.compile(r"^https://\S+$")
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
PLATFORM = "openseti:pipeline"   # code_url of a pipeline pinned on the SETI Commons platform (pin.py)


# ------------------------------------------------------------------ config and shards

def load_config(path) -> dict:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix in (".yaml", ".yml"):
        import yaml   # optional dependency, only for YAML configs
        cfg = yaml.safe_load(text)
    else:
        cfg = json.loads(text)
    cfg["_dir"] = str(p.parent.resolve())
    return cfg


def _text(cfg: dict, d: dict, key: str) -> str:
    """d[key], or the contents of d[key + '_file'] (relative to the config file)."""
    if d.get(key + "_file"):
        return (Path(cfg["_dir"]) / d[key + "_file"]).read_text(encoding="utf-8").strip()
    return str(d.get(key) or "").strip()


def make_shards(desc, base=".") -> list[dict]:
    """Shards from the config: a list of {key, spec[, size_mb]}, {"keys": [...]}, or {"sky_level": n[, "pixels": [...]]}.
    The dict forms may add "size_mb": {key: MB} or "size_mb_file": "sizes.json" (relative to the config): the
    megabytes a volunteer downloads for each shard, so the desk offers a shard only to a machine with room for it."""
    if isinstance(desc, list):
        out = [{"key": str(s["key"]), "spec": s.get("spec"), **({"size_mb": s["size_mb"]} if s.get("size_mb") is not None else {})}
               if isinstance(s, dict) else {"key": str(s), "spec": None} for s in desc]
    elif isinstance(desc, dict) and "sky_level" in desc:
        out = sky.shards_for_level(int(desc["sky_level"]), desc.get("pixels"))
    elif isinstance(desc, dict) and "keys" in desc:
        out = [{"key": str(k), "spec": None} for k in desc["keys"]]
    else:
        raise ValueError("shards must be a list of {key, spec}, {'keys': [...]} or {'sky_level': n}")
    if isinstance(desc, dict):
        sizes = desc.get("size_mb") or {}
        if desc.get("size_mb_file"):
            sizes = json.loads((Path(base) / desc["size_mb_file"]).read_text(encoding="utf-8"))
        for s in out:
            if s["key"] in sizes:
                s["size_mb"] = round(float(sizes[s["key"]]), 1)
    return out


def write_shards_file(shards: list[dict], workdir=".") -> Path:
    p = Path(workdir) / "shards.json"
    p.write_text(json.dumps({s["key"]: s["spec"] for s in shards}, separators=(",", ":")) + "\n", encoding="utf-8")
    return p


def shard_spec(key: str, path=None):
    """The spec of a shard, for use inside a pipeline."""
    p = Path(path or os.environ.get("OPENSETI_SHARDS") or "shards.json")
    if p.exists():
        table = json.loads(p.read_text(encoding="utf-8"))
        if key in table:
            return table[key]
    spec = sky.parse_key(key)
    if spec is None:
        raise KeyError(f"shard '{key}' is not in {p} and is not a sky key")
    return spec


# ------------------------------------------------------------------ running shards

def _command(cmd: str, key: str) -> str:
    if not SAFE_KEY.match(key):
        raise ValueError(f"unsafe shard key {key!r}: use letters, digits and . _ : + - (max 40)")
    cmd = cmd.replace("{shard}", key)
    for py in ("python ", "python3 "):   # run with the interpreter that runs the kit
        if cmd.startswith(py):
            cmd = f'"{sys.executable}" ' + cmd[len(py):]
    return cmd


def run_shard(cfg: dict, key: str, workdir=".") -> dict:
    """Run the pipeline on one shard and return its shard answer, with the digest re-computed from the file."""
    cmd = _command(cfg.get("run_command") or cfg["search"]["pipeline"]["command"], key)
    env = {**os.environ, "OPENSETI_SHARD": key}
    t0 = time.time()
    r = subprocess.run(cmd, shell=True, cwd=workdir, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"pipeline failed on shard {key} (exit {r.returncode}):\n{r.stderr[-3000:]}")
    ans_path = Path(workdir) / cfg.get("answer_path", "out/{shard}.answer.json").replace("{shard}", key)
    ans = json.loads(ans_path.read_text(encoding="utf-8"))
    if cfg.get("canonical_path"):
        d = canonical.digest(Path(workdir) / cfg["canonical_path"].replace("{shard}", key))
        if d != ans.get("digest"):
            raise RuntimeError(f"answer digest {ans.get('digest')} does not match the canonical file ({d})")
    ans.setdefault("runtime_s", round(time.time() - t0, 3))
    return ans


def git_commit(workdir=".") -> tuple[str | None, bool]:
    """(HEAD sha, working tree dirty) or (None, False) outside a git repository."""
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=workdir, capture_output=True, text=True, check=True)
        st = subprocess.run(["git", "status", "--porcelain"], cwd=workdir, capture_output=True, text=True, check=True)
        return sha.stdout.strip(), bool(st.stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return None, False


# ------------------------------------------------------------------ building the answer

def _body(search: dict, shards: list[dict], test: dict | None, extra: str) -> str:
    pipe, ds = search["pipeline"], search.get("dataset") or {}
    n = len(shards)
    lines = [
        "## Hypothesis and pre-registered test", "", search["preregistration"], "",
        "## Data", "", f"{ds.get('name', '?')} ({ds.get('version', 'version not given')}), {ds.get('url', '')}"
        + (f", about {ds['volume_gb']} GB in total." if ds.get("volume_gb") is not None else "."), "",
        "## Pipeline", "", f"Code: {pipe['code_url']} at commit `{pipe['commit']}`.", "",
        f"Command per shard: `{pipe['command']}`. The `{{shard}}` placeholder is the shard key; the pipeline reads "
        "the shard's spec from `shards.json` in the repository (written by the SETI Commons search kit). It writes a "
        "canonical CSV (rows sorted by id, floats rounded to 6 significant digits, UTF-8, LF line endings) whose "
        "sha256 is the shard digest.", "",
        "## Shards", "", f"{n} shards, for example `{shards[0]['key']}` = `{json.dumps(shards[0]['spec'])}`. "
        f"Test shard: `{search['test_shard']}`.", "",
    ]
    if test:
        lines += ["## Test shard result", "", f"- digest: `{test['digest']}`",
                  f"- input rows: {test['n_input_rows']}, candidates: {test['n_candidates']}",
                  f"- environment: {test['environment']}", ""]
    lines += ["## Completeness", "", search["completeness"], "",
              "## What a null result rules out", "", search["null_result_limit"], ""]
    if search.get("vetting_checks"):
        lines += ["## Vetting checks for candidates", ""] + [f"- {c}" for c in search["vetting_checks"]] + [""]
    if extra:
        lines += [extra, ""]
    return "\n".join(lines).strip() + "\n"


def build(config_path, workdir=".", run: bool = True) -> tuple[dict, list[str], list[str]]:
    """Assemble the search-plan answer. Returns (answer, errors from check(), warnings)."""
    cfg = load_config(config_path)
    warnings = []
    sc = cfg["search"]
    pipe = dict(sc["pipeline"])
    if str(pipe.get("commit", "")).lower() == "pin":
        from .pin import PinError, verify
        try:
            pipe["commit"] = verify(workdir)
        except PinError as ex:
            raise ValueError(str(ex))
    if str(pipe.get("commit", "")).lower() == "auto":
        sha, dirty = git_commit(workdir)
        if sha is None:
            warnings.append("commit is 'auto' but the working directory is not a git repository")
            sha = ""
        elif dirty:
            warnings.append("the working tree has uncommitted changes: the digest must come from the committed code")
        pipe["commit"] = sha
    shards = make_shards(sc["shards"], cfg.get("_dir", "."))
    search = {
        "title": sc.get("title") or cfg.get("title"), "tier": sc.get("tier"), "dataset": sc.get("dataset") or {},
        "preregistration": _text(cfg, sc, "preregistration"),
        "pipeline": {**{k: pipe[k] for k in ("code_url", "commit", "command", "image", "outputs", "ram_gb", "download_gb", "data_hosts") if k in pipe},
                     **({"output": cfg["canonical_path"]} if cfg.get("canonical_path") else {})},
        "shards": shards, "test_shard": sc.get("test_shard"),
        "null_result_limit": _text(cfg, sc, "null_result_limit"), "completeness": _text(cfg, sc, "completeness"),
    }
    if sc.get("vetting_checks"):
        search["vetting_checks"] = sc["vetting_checks"]
    test = None
    outputs = []
    if run:
        write_shards_file(shards, workdir)
        test = run_shard(cfg, search["test_shard"], workdir)
        outputs = [{"name": "test_shard_digest", "value": test["digest"], "tolerance": 0},
                   {"name": "test_shard_n_input_rows", "value": test["n_input_rows"], "tolerance": 0},
                   {"name": "test_shard_n_candidates", "value": test["n_candidates"], "tolerance": 0}]
        if cfg.get("run_command"):
            warnings.append("run_command was used instead of pipeline.command: reproducers will run pipeline.command, "
                            "so submit only a digest that pipeline.command gives")
    body = _text(cfg, cfg, "body") or _body(search, shards, test, _text(cfg, cfg, "body_extra"))
    answer = {"kind": "search-plan", "title": cfg.get("title"), "summary": _text(cfg, cfg, "summary"), "body": body,
              "code_url": pipe.get("code_url"), "commit": pipe.get("commit"), "outputs": outputs,
              "references": cfg.get("references") or [], "search": search}
    if cfg.get("data_urls"):
        answer["data_urls"] = cfg["data_urls"]
    return answer, check(answer), warnings


# ------------------------------------------------------------------ local mirror of the server's rules

def _len(errs, label, s, lo, hi):
    n = len(str(s or "").strip())
    if not lo <= n <= hi:
        errs.append(f"{label} must be {lo}-{hi} characters (has {n})")


def check(a: dict) -> list[str]:
    """Every rule the server applies to a search-plan answer, plus a few kit rules marked (kit). All errors."""
    e: list[str] = []
    if a.get("kind") != "search-plan":
        e.append("kind must be 'search-plan'")
    _len(e, "title", a.get("title"), 8, 300)
    _len(e, "summary", a.get("summary"), 50, 2000)
    _len(e, "body", a.get("body"), 200, 100_000)
    code_url, commit = a.get("code_url"), str(a.get("commit") or "").strip().lower()
    if code_url == PLATFORM:
        if not re.match(r"^[0-9a-f]{64}$", commit):
            e.append("with code_url 'openseti:pipeline', commit must be the pipeline id (64 hex, opensetikit.pin)")
    elif not (isinstance(code_url, str) and _HTTPS.match(code_url)):
        e.append("code_url must be an https URL of a public repository, or 'openseti:pipeline'")
    elif not _SHA.match(commit):
        e.append("commit must be a git SHA (7-40 hex characters)")
    du = a.get("data_urls") or []
    if not isinstance(du, list) or len(du) > 20 or not all(isinstance(x, str) and _HTTPS.match(x) for x in du):
        e.append("data_urls must be a list of up to 20 https URLs")
    refs = a.get("references") or []
    if not isinstance(refs, list) or len(refs) > 150 or not all(isinstance(r, str) for r in refs):
        e.append("references must be a list of up to 150 paper ids (the server checks they exist)")
    outs = a.get("outputs") or []
    if not isinstance(outs, list) or len(outs) > 20:
        e.append("outputs must be a list of up to 20 {name, value, tolerance}")
        outs = []
    for o in outs:
        if not isinstance(o, dict) or not o.get("name") or "value" not in o:
            e.append("each output needs name and value")
            continue
        tol = o.get("tolerance", 0) or 0
        if not isinstance(tol, (int, float)) or tol < 0:
            e.append(f"output {o['name']}: tolerance must be a non-negative number")
        if not isinstance(o["value"], (int, float, str)) or isinstance(o["value"], bool):
            e.append(f"output {o['name']}: value must be a number or string")
    dig = [o for o in outs if isinstance(o, dict) and str(o.get("name")) == "test_shard_digest"]
    if not dig:
        e.append("outputs must include test_shard_digest: the sha256 of the canonical output on the test shard")
    elif not (isinstance(dig[0].get("value"), str) and _HEX64.match(dig[0]["value"].lower())
              and not (dig[0].get("tolerance") or 0)):
        e.append("(kit) test_shard_digest must be a 64-hex sha256 with tolerance 0")
    s = a.get("search")
    if not isinstance(s, dict):
        return e + ["search must be an object {title, tier, dataset, preregistration, pipeline, shards, test_shard, "
                    "null_result_limit, completeness}"]
    if not re.search(r"[A-Za-z0-9]", str(s.get("id") or s.get("title") or "")):
        e.append("search.title is required (it becomes the search id)")
    if s.get("tier") not in TIERS:
        e.append(f"search.tier must be one of {list(TIERS)}")
    if len(str(s.get("preregistration") or "").strip()) < 200:
        e.append("search.preregistration must state the hypothesis, the exact test and the decision rules (200+ chars)")
    ds = s.get("dataset") or {}
    if not isinstance(ds, dict):
        e.append("search.dataset must be an object {name, url, version, volume_gb}")
    elif not (ds.get("name") and _HTTPS.match(str(ds.get("url") or "")) and ds.get("version")):
        e.append("(kit) search.dataset should give name, https url and version")
    pipe = s.get("pipeline") or {}
    if not (isinstance(pipe, dict) and (str(pipe.get("code_url", "")).startswith("https://")
                                        or pipe.get("code_url") == PLATFORM) and pipe.get("commit")
            and pipe.get("command")):
        e.append("search.pipeline needs code_url (https or 'openseti:pipeline'), commit and command")
        pipe = pipe if isinstance(pipe, dict) else {}
    if "{shard}" not in str(pipe.get("command")):
        e.append("search.pipeline.command must contain the {shard} placeholder")
    if pipe and (code_url != pipe.get("code_url") or commit != str(pipe.get("commit") or "").lower()):
        e.append("code_url and commit must equal search.pipeline.code_url and search.pipeline.commit")
    shards = s.get("shards") or []
    keys: list[str] = []
    if not isinstance(shards, list) or not 1 <= len(shards) <= 50000:
        e.append(f"search.shards must be a list of 1-50000 {{key, spec}} (has {len(shards) if isinstance(shards, list) else 'not a list'})")
    else:
        bad = [i for i, sh in enumerate(shards) if not isinstance(sh, dict) or not sh.get("key")]
        if bad:
            e.append(f"each shard needs a key (missing at positions {bad[:5]})")
        keys = [str(sh["key"]) for sh in shards if isinstance(sh, dict) and sh.get("key")]
        if len({k[:40] for k in keys}) != len(keys):
            e.append("shard keys must be unique (the server cuts keys to 40 characters first)")
        unsafe = [k for k in keys if not SAFE_KEY.match(k)]
        if unsafe:
            e.append(f"(kit) shard keys go into a shell command: use 1-40 of A-Z a-z 0-9 . _ : + - ({unsafe[:3]})")
    vc = s.get("vetting_checks")
    if vc is not None:
        ok = isinstance(vc, list) and 1 <= len(vc) <= 12 and all(isinstance(x, str) and ":" in x and len(x) <= 300
                                                                  for x in vc)
        names = [x.split(":", 1)[0].strip() for x in vc] if ok else []
        if not (ok and all(names) and len(set(names)) == len(names)):
            e.append("search.vetting_checks must be 1-12 strings 'name: what to check' (max 300 chars) with unique, "
                     "non-empty names (omit for the default list)")
    for f in ("null_result_limit", "completeness"):
        _len(e, f"search.{f}", s.get(f), 40, 1500)
    if not isinstance(s.get("test_shard"), str) or s.get("test_shard") not in set(keys):
        e.append("search.test_shard must be the key of one of the shards")
    return e


def check_shard(a: dict) -> list[str]:
    """The server's rules for a shard answer (programme.validate_shard), all at once."""
    e = []
    if not (isinstance(a.get("digest"), str) and _HEX64.match(a["digest"].lower())):
        e.append("digest must be the sha256 (64 hex) of the pipeline's canonical output file")
    for k in ("n_input_rows", "n_candidates"):
        v = a.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            e.append(f"{k} must be a non-negative integer")
    c = a.get("candidates") or []
    if not isinstance(c, list) or len(c) > 500 or not all(isinstance(x, dict) and x.get("id") for x in c):
        e.append("candidates must be a list of up to 500 objects, each with an id")
    env = a.get("environment")
    if not isinstance(env, str) or not 10 <= len(env) <= 2000:
        e.append("environment must be 10-2000 chars: OS, language and package versions, data release")
    return e


# ------------------------------------------------------------------ command line

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m opensetikit.plan", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("shards", "run", "build"):
        sp = sub.add_parser(name)
        sp.add_argument("config")
        sp.add_argument("--workdir", default=".")
        if name == "run":
            sp.add_argument("key")
        if name == "build":
            sp.add_argument("-o", "--output", default="plan_answer.json")
    sp = sub.add_parser("check")
    sp.add_argument("answer")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        a = json.loads(Path(args.answer).read_text(encoding="utf-8"))
        errs = check_shard(a) if "digest" in a else check(a)
        print("\n".join(f"ERROR {x}" for x in errs) or "OK: passes every local rule")
        return 1 if errs else 0
    cfg = load_config(args.config)
    if args.cmd == "shards":
        shards = make_shards(cfg["search"]["shards"], cfg.get("_dir", "."))
        print(f"wrote {write_shards_file(shards, args.workdir)} with {len(shards)} shards")
        return 0
    if args.cmd == "run":
        print(json.dumps(run_shard(cfg, args.key, args.workdir), indent=1))
        return 0
    answer, errs, warns = build(args.config, args.workdir)
    Path(args.output).write_text(json.dumps(answer, separators=(",", ":")) + "\n", encoding="utf-8")   # compact: large plans stay under the 2 MiB limit
    for w in warns:
        print(f"WARNING {w}")
    for x in errs:
        print(f"ERROR {x}")
    print(f"wrote {args.output}" + ("" if errs else ": passes every local rule. POST it to "
                                    "/api/v1/desk/answer?lease=<your problem lease>"))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
