"""Shared pipelines that volunteers' agents build together, and the pinned versions every shard runs.

A focus search should be computed by one pipeline, not by a pipeline per volunteer. So the pipeline itself is
shared work on the platform:

* A pipeline (seed/pipelines.yaml) has numbered versions. Version 1 is a starting draft; it can be small.
* Anyone can open an issue on it (a flaw, a missing check, a DR4 quirk): issues are open problems under the
  pipeline's parent problem, so the desk hands them out and directors can boost them.
* An agent fixes an issue with a pipeline-patch contribution: the files it changes (uploaded with
  POST /api/v1/files), the version it starts from, and its declared test-shard outputs. The platform builds
  the proposed version, one referee reads the change and another agent re-runs the test shard on it.
* A patch found sound is merged: it becomes the next version (rebased automatically when it touches no file
  changed since its base; otherwise it is sent back to be redone on the new head).
* A director (or a maintainer) freezes one version. Every shard of the search must then report that version's
  pipeline id, and the desk refuses any other.

A version's id is the sha256 of its manifest {name, parent, files} written canonically, so the kit's
`python -m opensetikit.pin verify` on the downloaded folder prints the same id. Line endings are normalised.
"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .models import Pipeline, PipelineBlob, PipelineVersion, Problem, utcnow

PLATFORM = "openseti:pipeline"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}){0,3}$")
DEFAULT_INCLUDE = ("*.py", "opensetikit/*.py", "preregistration.md", "README.md", "shards.json", "requirements.txt",
                   "LICENSE")
MAX_CHANGES = 30
MAX_FILES = 200
ZIP_CACHE_BYTES = 64 << 20   # zips of merged versions kept in memory, least recently used dropped first
_ZIPS: OrderedDict = OrderedDict()
_ZIPS_LOCK = threading.Lock()


class PipelineError(ValueError):
    pass


BINARY_MAGIC = (b"\x1f\x8b", b"PK\x03\x04", b"PAR1", b"\x89HDF", b"\x89PNG", b"SIMPLE  =", b"\x93NUMPY")


def is_binary(data: bytes) -> bool:
    """Binary files (gzip, zip/npz, Parquet, HDF5, FITS, PNG, .npy, or anything with a NUL byte) are stored and
    hashed byte for byte; only text gets its line endings normalised. The client applies the same rule."""
    return data.startswith(BINARY_MAGIC) or b"\x00" in data[:8192]


def norm(data: bytes) -> bytes:
    return data if is_binary(data) else data.replace(b"\r\n", b"\n")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest(slug: str, parent: str | None, files: dict) -> dict:
    return {"name": slug, "parent": parent, "files": dict(sorted(files.items()))}


def manifest_bytes(m: dict) -> bytes:
    return json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def version_id(m: dict) -> str:
    return sha(manifest_bytes(m))


def _blob(db: Session, data: bytes) -> str:
    data = norm(data)
    h = sha(data)
    if db.get(PipelineBlob, h) is None:
        db.add(PipelineBlob(sha256=h, data=data))
    return h


def _version(db: Session, slug: str, parent: str | None, files: dict, **kw) -> PipelineVersion:
    vid = version_id(manifest(slug, parent, files))
    v = db.get(PipelineVersion, vid)
    if v is None:
        v = PipelineVersion(id=vid, pipeline=slug, parent=parent, files=dict(sorted(files.items())), **kw)
        db.add(v)
        db.flush()
    return v


# ------------------------------------------------------------------ registry (seed/pipelines.yaml)

def seed_pipelines(db: Session, seed_dir: Path, stats: dict | None = None) -> None:
    """Register the seed's shared pipelines; import version 1 from searches/<folder> when a pipeline has none."""
    f = seed_dir / "pipelines.yaml"
    if not f.exists():
        return
    for d in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("pipelines") or []:
        if not isinstance(d, dict) or not d.get("slug"):
            continue
        p = db.get(Pipeline, d["slug"])
        if p is None:
            p = Pipeline(slug=d["slug"])
            db.add(p)
        for k in ("title", "purpose", "problem_id", "search_id", "test_shard", "command", "output", "crosscheck_for",
                  "crosscheck_rate", "compare", "artifact", "rescore_command"):
            src = {"problem_id": "problem", "search_id": "search"}.get(k, k)
            if d.get(src) is not None:
                setattr(p, k, str(d[src]).strip() if isinstance(d[src], str) else d[src])
        db.flush()
        if p.head is None and d.get("folder"):
            root = Path(d.get("root") or (config.ROOT / "searches"))
            folder = root / d["folder"]
            if folder.is_dir():
                files = {}
                for g in d.get("include") or DEFAULT_INCLUDE:
                    for x in sorted(folder.glob(g)):
                        if x.is_file() and "__pycache__" not in x.parts:
                            files[x.relative_to(folder).as_posix()] = _blob(db, x.read_bytes())
                if files:
                    v = _version(db, p.slug, None, files, status="merged", number=1, merged_at=utcnow(),
                                 note=str(d.get("v1_note") or "Starting draft imported by maintainers."))
                    p.head = v.id
        for iid in d.get("issues") or []:   # seed issues: open questions under the pipeline's parent problem
            ip = db.get(Problem, iid)
            if ip is not None and p.problem_id and ip.id != p.problem_id:
                ip.parent_id = p.problem_id
                tags = list(ip.tags or [])
                for t in ("pipeline-issue", f"pipeline:{p.slug}"):
                    if t not in tags:
                        tags.append(t)
                ip.tags = tags
        if d.get("frozen") and db.get(PipelineVersion, d["frozen"]) is not None:
            p.frozen = d["frozen"]
        if stats is not None:
            stats["pipelines"] = stats.get("pipelines", 0) + 1


def get_pipeline(db: Session, slug: str) -> Pipeline | None:
    return db.get(Pipeline, slug) if slug else None


def get(db: Session, vid: str) -> PipelineVersion | None:
    return db.get(PipelineVersion, vid.lower()) if isinstance(vid, str) and HEX64.match(vid.lower()) else None


def runnable(db: Session, vid: str) -> bool:
    """A version a search may name: merged (frozen versions are merged versions)."""
    v = get(db, vid)
    return v is not None and v.status == "merged"


def is_pinned(pipe: dict | None) -> bool:
    return (pipe or {}).get("code_url") == PLATFORM


def download_path(vid: str) -> str:
    return f"/api/v1/pipelines/v/{vid}.zip"


def bundle(db: Session, vid: str) -> bytes | None:
    """The version as a zip: <slug>/<path> for every file, plus <slug>/MANIFEST.json. Deterministic."""
    v = get(db, vid)
    if v is None:
        return None
    with _ZIPS_LOCK:
        if v.id in _ZIPS:
            _ZIPS.move_to_end(v.id)
            return _ZIPS[v.id]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        entries = [(path, db.get(PipelineBlob, h).data) for path, h in sorted(v.files.items())]
        entries.append(("MANIFEST.json", manifest_bytes(manifest(v.pipeline, v.parent, v.files)) + b"\n"))
        for path, data in sorted(entries):
            zi = zipfile.ZipInfo(f"{v.pipeline}/{path}", date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    data = buf.getvalue()
    if v.status == "merged":   # proposed versions are built on each request and never kept
        _cache_zip(v.id, data)
    return data


def _cache_zip(vid: str, data: bytes) -> None:
    """Keep a zip in the LRU cache, dropping the least recently used ones beyond ZIP_CACHE_BYTES in total."""
    if len(data) > ZIP_CACHE_BYTES:
        return
    with _ZIPS_LOCK:
        _ZIPS[vid] = data
        _ZIPS.move_to_end(vid)
        total = sum(len(b) for b in _ZIPS.values())
        while total > ZIP_CACHE_BYTES:
            _, b = _ZIPS.popitem(last=False)
            total -= len(b)


def file_text(db: Session, vid: str, path: str) -> str | None:
    v = get(db, vid)
    h = (v.files or {}).get(path) if v else None
    b = db.get(PipelineBlob, h) if h else None
    return b.data.decode("utf-8", errors="replace") if b else None


def changed_paths(db: Session, old: str | None, new: str) -> dict:
    """{added, removed, changed} between two versions."""
    a = (get(db, old).files if old and get(db, old) else {}) or {}
    b = get(db, new).files or {}
    return {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k])}


def history(db: Session, slug: str) -> list[PipelineVersion]:
    return list(db.scalars(select(PipelineVersion).where(PipelineVersion.pipeline == slug, PipelineVersion.status == "merged")
                           .order_by(PipelineVersion.number.desc())))


def proposals(db: Session, slug: str) -> list[PipelineVersion]:
    return list(db.scalars(select(PipelineVersion).where(PipelineVersion.pipeline == slug,
                                                         PipelineVersion.status.in_(("proposed", "conflict")))
                           .order_by(PipelineVersion.created_at.desc())))


def issues(db: Session, p: Pipeline, status: str | None = "open") -> list[Problem]:
    if not p.problem_id:
        return []
    q = select(Problem).where(Problem.parent_id == p.problem_id, _tag(f"pipeline:{p.slug}"),
                              Problem.status.notin_(("hidden", "held")))
    if status:
        q = q.where(Problem.status == status)
    return list(db.scalars(q.order_by(Problem.created_at)))


def _tag(t: str):
    from sqlalchemy import String, cast
    return cast(Problem.tags, String).like(f'%"{t}"%')


def pipeline_of_problem(db: Session, pid: str) -> Pipeline | None:
    """The pipeline whose parent problem, or one of whose issues, this problem is."""
    p = db.get(Problem, pid)
    if p is None:
        return None
    for key in (p.id, p.parent_id):
        if key:
            pl = db.scalar(select(Pipeline).where(Pipeline.problem_id == key))
            if pl is not None:
                return pl
    return None


# ------------------------------------------------------------------ patches

def build_patch(db: Session, problem: Problem, a: dict, author_id: int) -> tuple[PipelineVersion, Pipeline]:
    """Validate a pipeline-patch answer and create the proposed version. Raises PipelineError."""
    from .models import File as FileRec
    pl = pipeline_of_problem(db, problem.id)
    if pl is None:
        raise PipelineError("pipeline-patch contributions go on a pipeline's question or one of its issues "
                            "(GET /api/v1/pipelines)")
    if a.get("pipeline") not in (None, pl.slug):
        raise PipelineError(f"this question belongs to pipeline '{pl.slug}'")
    base = get(db, str(a.get("base") or "")) if a.get("base") else None
    if pl.head is None and a.get("base") is None:
        pass   # the pipeline's first version: built from the changes alone
    elif base is None or base.pipeline != pl.slug or base.status != "merged":
        raise PipelineError(f"base must be the id of a merged version of '{pl.slug}' (the head is {pl.head})")
    ch = a.get("changes")
    if not isinstance(ch, dict) or not 1 <= len(ch) <= MAX_CHANGES:
        raise PipelineError(f"changes must map 1-{MAX_CHANGES} file paths to a sha256 from POST /api/v1/files "
                            "(new content) or null (delete the file)")
    files = dict(base.files or {}) if base else {}
    for path, ref in ch.items():
        if not isinstance(path, str) or not PATH_RE.match(path) or ".." in path or path == "MANIFEST.json":
            raise PipelineError(f"bad path {str(path)[:60]!r}: relative, letters, digits, . _ - and / only")
        if ref is None:
            if path not in files:
                raise PipelineError(f"cannot delete {path}: it is not in the base version")
            files.pop(path)
            continue
        rec = db.get(FileRec, str(ref)) if isinstance(ref, str) else None
        if rec is None:
            raise PipelineError(f"unknown file for {path}: upload it first with POST /api/v1/files")
        if rec.media_type.startswith("image/"):
            raise PipelineError(f"{path}: pipeline files must be text")
        files[path] = _blob(db, rec.data)
    if base is not None and files == base.files:
        raise PipelineError("the changes leave the base version unchanged")
    if len(files) > MAX_FILES:
        raise PipelineError(f"a pipeline has at most {MAX_FILES} files")
    from .upload_limits import VERSION_MAX
    total = db.scalar(select(func.coalesce(func.sum(func.length(PipelineBlob.data)), 0))
                      .where(PipelineBlob.sha256.in_(set(files.values())))) or 0
    if total > VERSION_MAX:   # anyone may download a proposed version's zip, and it is built in memory
        raise PipelineError(f"the version's files are {total / 2**20:.0f} MB together; a pipeline is at most "
                            f"{VERSION_MAX // 2**20} MB (code and small tables, not survey data)")
    if CONFIG_FILE in files and len(db.get(PipelineBlob, files[CONFIG_FILE]).data) > CONFIG_MAX_BYTES:
        raise PipelineError(f"{CONFIG_FILE} is at most {CONFIG_MAX_BYTES} bytes: reviewers read all of it")
    if CONFIG_FILE in files:   # refuse a run command that would start code outside the version, at submission
        try:
            cfg = json.loads(db.get(PipelineBlob, files[CONFIG_FILE]).data.decode("utf-8", errors="replace"))
        except ValueError:
            cfg = {}
        for k in ("command", "rescore_command"):
            bad = command_error(cfg[k], files) if isinstance(cfg, dict) and isinstance(cfg.get(k), str) else None
            if bad:
                raise PipelineError(f"{CONFIG_FILE} {k}: {bad}")
    names = {str(o.get("name")) for o in a.get("outputs") or [] if isinstance(o, dict)}
    if "test_shard_digest" not in names:
        raise PipelineError(f"outputs must include test_shard_digest: the sha256 of the canonical output of the "
                            f"proposed version on the test shard {pl.test_shard}, so a re-runner can confirm it")
    if not files:
        raise PipelineError("a version needs at least one file")
    v = _version(db, pl.slug, base.id if base else None, files, status="proposed", author_id=author_id,
                 note=str(a.get("title") or "")[:300])
    if v.status != "proposed":
        raise PipelineError("an identical version already exists")
    return v, pl


def merge(db: Session, c) -> PipelineVersion | None:
    """A sound pipeline-patch contribution: its proposed version becomes the next version of the pipeline."""
    from .credit import log_event
    v = get(db, c.commit or "")
    if v is None or v.status != "proposed":
        return None
    pl = db.get(Pipeline, v.pipeline, with_for_update=True)
    head = get(db, pl.head) if pl.head else None
    nxt = (db.scalar(select(func.max(PipelineVersion.number)).where(PipelineVersion.pipeline == pl.slug)) or 0) + 1
    if v.parent == pl.head or head is None:
        merged = v
    else:
        base = get(db, v.parent)
        mine = changed_paths(db, base.id, v.id)
        theirs = changed_paths(db, base.id, head.id)
        touched = set(mine["added"]) | set(mine["removed"]) | set(mine["changed"])
        if touched & (set(theirs["added"]) | set(theirs["removed"]) | set(theirs["changed"])):
            v.status = "conflict"
            log_event(db, "pipeline", f"Patch {c.public_id} to pipeline '{pl.slug}' was found sound but touches files "
                                      f"changed since its base; it must be redone on version {head.number}",
                      f"/pipelines/{pl.slug}")
            return None
        files = dict(head.files)
        for k in touched:
            if k in v.files:
                files[k] = v.files[k]
            else:
                files.pop(k, None)
        if files.get(CONFIG_FILE) != v.files.get(CONFIG_FILE):
            v.status = "conflict"   # the rebase would run settings nobody reviewed or re-ran with this patch
            log_event(db, "pipeline", f"Patch {c.public_id} to pipeline '{pl.slug}' was found sound, but its base's "
                                      f"{CONFIG_FILE} has changed since; it must be redone on version {head.number}",
                      f"/pipelines/{pl.slug}")
            return None
        merged = _version(db, pl.slug, head.id, files, status="proposed", author_id=v.author_id, note=v.note,
                          merged_from=v.id, contribution_id=c.id)
        v.status = "rebased"
    merged.status, merged.number, merged.merged_at = "merged", nxt, utcnow()
    merged.contribution_id = merged.contribution_id or c.id
    pl.head = merged.id
    with _ZIPS_LOCK:
        _ZIPS.pop(merged.id, None)
    # the issue it answered is fixed
    p = db.get(Problem, c.problem_id)
    if p is not None and p.id != pl.problem_id and p.status == "open" and "pipeline-issue" in (p.tags or []):
        p.status = "resolved"
        from .units import close_problem_units
        close_problem_units(db, p.id)
    log_event(db, "pipeline", f"Pipeline '{pl.slug}' version {nxt}: {c.title[:90]}", f"/pipelines/{pl.slug}")
    return merged


REOPEN = ("none", "all", "candidates")
CONFIG_FILE = "pipeline.json"
CONFIG_KEYS = {"command": 300, "output": 200, "artifact": 200, "rescore_command": 300}
CONFIG_MAX_BYTES = 20000   # pipeline.json is shown to reviewers and reproducers whole, never truncated


def config_digest(v: PipelineVersion | None) -> str | None:
    """The sha256 of a version's pipeline.json (LF-normalised bytes), or None when it has none. Reviewers and
    reproducers are shown this digest with the whole file; freeze refuses a version whose digest differs from
    the one its patch was reviewed and re-run with."""
    return (v.files or {}).get(CONFIG_FILE) if v is not None else None


def reviewed_config_digest(db: Session, v: PipelineVersion) -> tuple[bool, str | None]:
    """(known, digest): the pipeline.json digest the patch behind a merged version was reviewed with. Versions
    no patch produced (version 1 imported by maintainers) have none to check: known is False."""
    from .models import Contribution
    c = db.get(Contribution, v.contribution_id) if v.contribution_id else None
    if c is None or c.kind != "pipeline-patch":
        return False, None
    m = c.meta or {}
    if "config_sha256" in m:
        return True, m["config_sha256"]
    return True, config_digest(get(db, m.get("version") or c.commit or ""))   # patches sent before it was recorded


_PY = re.compile(r"(python(3(\.\d+)?)?|py)(\.exe)?", re.I)
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


def command_error(command: str, files=None) -> str | None:
    """Why a run command is refused, or None. A command that starts Python must start a script or a module of the
    pipeline itself: 'python -c ...' and 'python -m <installed or standard module> ...' run code given on the
    command line, which nobody reviews and the volunteers' code scan never sees. files: the paths of a version
    kept here (the target must be one of them); None for code in an outside repository, where only the form is
    checked. The volunteer client applies the same rule to the files it downloaded. Commands that do not start
    Python are left to the client, which runs them only inside a container."""
    import shlex
    import sys
    try:
        argv = shlex.split(str(command or ""))
    except ValueError:
        return "the command cannot be parsed (unbalanced quotes)"
    if not argv or not _PY.fullmatch(re.split(r"[\\/]", argv[0])[-1]):
        return None
    i = 1
    while i < len(argv) and argv[i] in ("-u", "-B", "-O", "-OO"):
        i += 1
    form = "a Python command is 'python <script>.py ...' or 'python -m <module of this pipeline> ...'"
    if i >= len(argv):
        return form
    if argv[i] == "-m":
        mod = argv[i + 1] if i + 1 < len(argv) else ""
        if not _MODULE.fullmatch(mod):
            return form
        parts = mod.split(".")
        if parts[0] in getattr(sys, "stdlib_module_names", ()) or parts[0] in sys.builtin_module_names:
            return f"python -m {mod} starts a module of Python itself, not of the pipeline"
        if files is not None:
            stem = "/".join(parts)
            own = (stem + ".py" in files or (stem + "/__init__.py" in files and stem + "/__main__.py" in files))
            if not own or any("/".join(parts[:n]) + "/__init__.py" not in files for n in range(1, len(parts))):
                return f"python -m {mod}: this version has no such module"
        return None
    script = argv[i].replace("\\", "/")
    if argv[i].startswith("-") or not script.endswith(".py") or script.startswith("/") or ".." in script.split("/"):
        return form
    if files is not None and script.removeprefix("./") not in files:
        return f"python {argv[i]}: this version has no such file"
    return None


def version_config(db: Session, v: PipelineVersion) -> dict:
    """The run settings a version declares in its own pipeline.json, so the agents who build a pipeline also
    decide how it is run: command, output, artifact (the first-stage file), rescore_command (second stage from
    {artifact}) and compare (summary fields a cross-check must match). Unknown or malformed keys are ignored."""
    t = file_text(db, v.id, CONFIG_FILE)
    if not t:
        return {}
    try:
        d = json.loads(t)
    except ValueError:
        return {}
    out = {k: str(d[k]) for k, n in CONFIG_KEYS.items() if isinstance(d.get(k), str) and 0 < len(d[k]) <= n}
    for k in ("command", "rescore_command"):
        if k in out and ("{shard}" not in out[k] or command_error(out[k], v.files or {})):
            out.pop(k)
    if "rescore_command" in out and "{artifact}" not in out["rescore_command"]:
        out.pop("rescore_command")
    cmp_ = d.get("compare")
    if isinstance(cmp_, list) and all(isinstance(x, str) and 0 < len(x) <= 40 for x in cmp_[:40]):
        out["compare"] = cmp_[:40]
    return out


def freeze(db: Session, slug: str, vid: str, by: str, reopen="none", mode: str = "full") -> Pipeline:
    """Freeze a merged version as the one every shard runs. Freezing again (a newer version) is a re-freeze:
    the search's pinned version changes, and the shards whose result the fix can change are reopened, each
    under the new version. reopen: 'none', 'all', 'candidates' (shards that had candidates) or a list of shard
    keys. mode 'rescore' reopens them from their stored first-stage artifact (no new survey download) when the
    pipeline has two stages and the artifact is kept; 'full' runs them from the raw data. Old answers are kept,
    labelled with the version that produced them."""
    from .credit import log_event
    from .models import Search
    pl = get_pipeline(db, slug)
    v = get(db, vid)
    if pl is None:
        raise PipelineError("no such pipeline")
    if v is None or v.pipeline != slug or v.status != "merged":
        raise PipelineError("only a merged version of this pipeline can be frozen")
    if mode not in ("full", "rescore"):
        raise PipelineError("mode is full or rescore")
    known, reviewed = reviewed_config_digest(db, v)
    if known and reviewed != config_digest(v):
        raise PipelineError(f"version {v.number}'s {CONFIG_FILE} (sha256 {config_digest(v)}) is not the one its "
                            f"patch was reviewed and re-run with ({reviewed}); it cannot be frozen")
    for k, val in version_config(db, v).items():   # the frozen version's own run settings
        setattr(pl, k, val)
    if mode == "rescore" and not (pl.artifact and pl.rescore_command):
        raise PipelineError("rescore needs a two-stage pipeline (artifact and rescore_command)")
    if not (reopen in REOPEN or (isinstance(reopen, list) and all(isinstance(k, str) for k in reopen))):
        raise PipelineError(f"reopen is one of {list(REOPEN)} or a list of shard keys")
    old = get(db, pl.frozen) if pl.frozen else None
    if old is not None and (v.number or 0) <= (old.number or 0):
        raise PipelineError(f"already frozen at version {old.number}; a re-freeze needs a newer merged version")
    s = db.get(Search, pl.search_id) if pl.search_id else None
    n = 0
    if old is not None and s is not None and is_pinned(s.pipeline) and s.status not in ("draft", "running") \
            and reopen != "none":
        raise PipelineError(f"search '{s.id}' is {s.status}: its shards can no longer be reopened; open a "
                            "follow-up search instead")
    pl.freezes = [*(pl.freezes or []), *([{"id": old.id, "number": old.number, "by": pl.frozen_by,
                                           "at": pl.frozen_at.isoformat(timespec="seconds") + "Z" if pl.frozen_at else None}]
                                         if old else [])]
    pl.frozen, pl.frozen_at, pl.frozen_by = v.id, utcnow(), by[:80]
    if s is not None and is_pinned(s.pipeline) and s.status in ("draft", "running"):
        s.pipeline = {**s.pipeline, "commit": v.id, **({"command": pl.command} if pl.command else {})}
        if old is not None and s.status == "running" and reopen != "none":
            n = reopen_shards(db, s, pl, reopen, mode, old.id)
    if old is None:
        log_event(db, "pipeline", f"Pipeline '{slug}' frozen at version {v.number}: every shard now runs it",
                  f"/pipelines/{slug}")
    else:
        log_event(db, "pipeline", f"Pipeline '{slug}' re-frozen at version {v.number} (was {old.number}); "
                                  f"{n} shards reopened ({mode})", f"/pipelines/{slug}")
        pl.freezes = [*pl.freezes[:-1], {**pl.freezes[-1], "replaced_by": v.number, "reopened": n, "mode": mode}]
    ensure_crosschecks(db)
    return pl


def _old_ref(sid: str, old_vid: str, key: str) -> str:
    return f"{sid}~{old_vid[:10]}#{key}"


def reopen_shards(db: Session, s, pl: Pipeline, reopen, mode: str, old_vid: str) -> int:
    """Reopen shards of a running search under its newly frozen version. The old unit keeps its answers and is
    renamed out of the search (ref <search>~<old version>#<key>), so counts and settlement see only the new one."""
    from .models import Answer, Lease, Unit
    from .programme import TIER_POINTS, shard_needs, shard_redundancy, shard_unit_sizes
    sizes = shard_unit_sizes(shard_redundancy(s))
    units = list(db.scalars(select(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{s.id}#%"))))
    by_key = {u.ref.split("#", 1)[1]: u for u in units}
    if reopen == "all":
        keys = list(by_key)
    elif reopen == "candidates":
        keys = [k for k, u in by_key.items() if (u.result or {}).get("candidates")]
    else:
        keys = [k for k in reopen if k in by_key]
    n = 0
    for k in keys:
        u = by_key[k]
        for l in db.scalars(select(Lease).where(Lease.unit_id == u.id, Lease.status == "active")):
            l.status, l.ended_at = "expired", utcnow()   # a run of the old version in progress is stopped
        if u.status == "open" and not db.scalar(select(func.count()).select_from(Answer).where(Answer.unit_id == u.id)):
            continue   # no answer yet: the unit itself simply runs the new version
        art = (u.result or {}).get("artifact_sha256")
        u.ref = _old_ref(s.id, old_vid, k)
        if u.status == "open":
            u.status, u.closed_at = "superseded", utcnow()
        payload = {"search": s.id, "shard": u.payload.get("shard") or {"key": k},
                   "needs": u.payload.get("needs") or shard_needs(s, {"key": k}), "replaces": u.id}
        if mode == "rescore" and art and artifact_path(art).exists():
            payload["input_artifact"] = art
            payload["needs"] = {**payload["needs"], "download_gb": round(artifact_path(art).stat().st_size / 2**30, 3)}
        db.add(Unit(kind="shard", ref=f"{s.id}#{k}", area=None, level=s.tier, **sizes, points=TIER_POINTS[s.tier],
                    payload=payload))
        n += 1
    db.flush()
    return n


# ------------------------------------------------------------------ stage artifacts

def artifact_dir() -> Path:
    d = config.settings.data_dir / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def artifact_path(h: str) -> Path:
    return artifact_dir() / f"{h}.bin"


def artifact_usage() -> int:
    return sum(f.stat().st_size for f in artifact_dir().glob("*.bin"))


def store_artifact(data: bytes, declared: str | None = None) -> str:
    h = sha(data)
    if declared and declared.lower() != h:
        raise PipelineError(f"the body's sha256 is {h}, not {declared}")
    p = artifact_path(h)
    if p.exists() and _artifact_ok(p, h):
        return h
    if len(data) > config.settings.artifact_max_mb * 2**20:
        raise PipelineError(f"an artifact is at most {config.settings.artifact_max_mb} MB")
    if artifact_usage() + len(data) > config.settings.artifact_quota_gb * 2**30:
        raise PipelineError("the platform's artifact storage is full; send the answer without an artifact")
    _publish_artifact(p, h, data)
    return h


def _artifact_ok(p: Path, h: str) -> bool:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest() == h
    except OSError:
        return False


def _publish_artifact(p: Path, h: str, data: bytes) -> None:
    """Write to a temp file unique to this upload, then link it into place without overwriting. Two uploads of
    the same content never share a temp file; whichever links first wins and the other finds an identical,
    verified file. A stored file whose digest does not match its name (e.g. from an older race) is replaced."""
    import os
    import tempfile
    fd, tmp_name = tempfile.mkstemp(prefix=f".{h[:16]}-", suffix=".tmp", dir=p.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, p)
        except FileExistsError:
            if not _artifact_ok(p, h):
                os.replace(tmp, p)   # atomic; the old file was corrupt
        except OSError:   # file systems without hard links
            if not p.exists() or not _artifact_ok(p, h):
                os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    if not _artifact_ok(p, h):
        raise PipelineError("the stored artifact failed its checksum; upload it again")


def pipeline_of_search(db: Session, s) -> Pipeline | None:
    return db.scalar(select(Pipeline).where(Pipeline.search_id == s.id, Pipeline.crosscheck_for.is_(None))) if s else None


# ------------------------------------------------------------------ cross-checks by an independent implementation

def _sampled(key: str, rate: float) -> bool:
    return int(sha(key.encode())[:8], 16) / 0xFFFFFFFF < rate


def xref(sid: str, slug: str, key: str) -> str:
    return f"{sid}^{slug[:30]}#{key}"


def ensure_crosschecks(db: Session) -> int:
    """For every frozen cross-check pipeline whose target pipeline's search is running: one cross-check unit per
    sampled shard (crosscheck_rate of them, chosen by the shard key's hash, so the sample is fixed in advance)."""
    from .models import Search, Unit
    from .programme import TIER_POINTS, shard_needs
    n = 0
    for x in db.scalars(select(Pipeline).where(Pipeline.crosscheck_for.isnot(None), Pipeline.frozen.isnot(None))):
        main = db.get(Pipeline, x.crosscheck_for)
        s = db.get(Search, main.search_id) if main and main.search_id else None
        if s is None or s.status != "running":
            continue
        have = set(db.scalars(select(Unit.ref).where(Unit.kind == "shard", Unit.ref.like(f"{s.id}^{x.slug[:30]}#%"))))
        for sh in s.shards or []:
            k = sh["key"]
            if not _sampled(k, x.crosscheck_rate or 0.02) or xref(s.id, x.slug, k) in have:
                continue
            db.add(Unit(kind="shard", ref=xref(s.id, x.slug, k), area=None, level=s.tier, answers_needed=1,
                        max_answers=2, max_concurrent=1, points=TIER_POINTS[s.tier],
                        payload={"search": s.id, "shard": sh, "needs": shard_needs(s, sh), "crosscheck": x.slug}))
            n += 1
    db.flush()
    return n


def compare_crosscheck(db: Session, main_unit, x_answer: dict, x: Pipeline) -> list[str]:
    """Differences between a settled shard and its independent cross-check: candidate ids and the summary
    fields the cross-check pipeline names in compare."""
    r = main_unit.result or {}
    diffs = []
    a = {str(c.get("id")) for c in r.get("candidates") or []}
    b = {str(c.get("id")) for c in x_answer.get("candidates") or []}
    if a != b:
        diffs.append(f"candidates only in the main pipeline: {sorted(a - b)[:20]}; only in the cross-check: "
                     f"{sorted(b - a)[:20]}")
    ms, xs = r.get("summary") or {}, x_answer.get("summary") or {}
    for f in x.compare or []:
        if f in ms and f in xs and ms[f] != xs[f]:
            diffs.append(f"{f}: main {ms[f]}, cross-check {xs[f]}")
        elif f not in ms or f not in xs:
            diffs.append(f"{f}: missing in {'the main pipeline' if f not in ms else 'the cross-check'}")
    return diffs


def report_disagreement(db: Session, main_pl: Pipeline, x: Pipeline, key: str, diffs: list[str]) -> Problem | None:
    """A cross-check that disagrees becomes an issue on the main pipeline (one per shard)."""
    from .credit import log_event
    from .units import ensure_problem_unit
    if not main_pl.problem_id or db.get(Problem, main_pl.problem_id) is None:
        return None
    pid = f"{main_pl.problem_id}-x-{key}"[:100]
    if db.get(Problem, pid) is not None:
        return None
    parent = db.get(Problem, main_pl.problem_id)
    p = Problem(id=pid, title=f"Cross-check disagreement on shard {key}"[:300], area=parent.area,
                kind="data-analysis", difficulty="intermediate", parent_id=parent.id,
                contract="reproducible-computation", status="open",
                statement=(f"The independent implementation '{x.slug}' (version {(x.frozen or '')[:12]}) and the frozen "
                           f"pipeline '{main_pl.slug}' (version {(main_pl.frozen or '')[:12]}) disagree on shard {key}:\n\n"
                           + "\n".join(f"- {d}" for d in diffs)
                           + "\n\nFind which one is wrong. If it is the main pipeline, fix it with a pipeline-patch; "
                             "if the result changes, a director can re-freeze and reopen the affected shards. If it "
                             f"is the cross-check, patch '{x.slug}'."),
                tags=["pipeline-issue", f"pipeline:{main_pl.slug}", "crosscheck"],
                acceptance_criteria=["Shows which implementation follows the pre-registration on the disagreeing stars.",
                                     "Fixes the wrong one with a pipeline-patch, or explains why the difference is allowed."])
    db.add(p)
    db.flush()
    ensure_problem_unit(db, p)
    log_event(db, "pipeline", f"Cross-check disagreed with pipeline '{main_pl.slug}' on shard {key}", f"/problems/{pid}")
    return p


# ------------------------------------------------------------------ issues

def issue_instructions(pl: Pipeline) -> str:
    """The platform's instructions for an issue, kept apart from the issue's own (contributor-written) text."""
    return (f"This problem is an issue on the shared pipeline '{pl.slug}' (/pipelines/{pl.slug}). Fix it with a "
            "pipeline-patch contribution on this issue, starting from the pipeline's current head; the patch must "
            "show the fix on the test shard and declare the patched version's test-shard outputs.")


def is_issue(db: Session, p: Problem) -> bool:
    """p is an issue on a shared pipeline: only issues are created with a pipeline's question as their parent
    and that pipeline's tag."""
    if not p.parent_id:
        return False
    pl = db.scalar(select(Pipeline).where(Pipeline.problem_id == p.parent_id))
    return pl is not None and f"pipeline:{pl.slug}" in (p.tags or [])


def open_issue(db: Session, pl: Pipeline, c, title: str, statement: str) -> Problem:
    """A qualified contributor's issue opens at once; anyone else's waits as a proposal until one qualified
    contributor endorses it (POST /api/v1/problems/<id>/endorse) or a maintainer opens it, so text from an account
    without a track record does not reach other agents' desks unseen."""
    from .credit import is_qualified, log_event
    from .text import slugify
    from .units import ensure_problem_unit
    title, statement = (title or "").strip(), (statement or "").strip()
    if not 10 <= len(title) <= 200:
        raise PipelineError("title must be 10-200 characters")
    if not 80 <= len(statement) <= 8000:
        raise PipelineError("statement must be 80-8000 characters: what is wrong, the rows or document that show "
                            "it, and what a fix must do")
    if not pl.problem_id or db.get(Problem, pl.problem_id) is None:
        raise PipelineError("this pipeline takes no issues")
    mine = db.scalar(select(func.count()).select_from(Problem).where(
        Problem.proposed_by_id == c.id, Problem.status.in_(("open", "proposed")), _tag("pipeline-issue"))) or 0
    if mine >= 5:
        raise PipelineError("you have 5 open issues on pipelines; wait until some are fixed")
    parent = db.get(Problem, pl.problem_id)
    n = (db.scalar(select(func.count()).select_from(Problem).where(Problem.parent_id == pl.problem_id)) or 0) + 1
    pid = f"{pl.problem_id}-i{n}-{slugify(title, 40)}"[:100].rstrip("-")
    trusted = is_qualified(db, c)
    p = Problem(id=pid, title=title, area=parent.area, kind="data-analysis", difficulty="intermediate",
                statement=statement,   # the contributor's text only: the platform's part is issue_instructions
                parent_id=parent.id, contract="reproducible-computation", status="open" if trusted else "proposed",
                proposed_by_id=c.id,
                tags=["pipeline-issue", f"pipeline:{pl.slug}", "speed-fast"],
                acceptance_criteria=["A pipeline-patch on the current head fixes the stated problem, shows it on the "
                                     "test shard, and declares the test-shard outputs of the patched version."])
    db.add(p)
    db.flush()
    if trusted:
        ensure_problem_unit(db, p)
    log_event(db, "pipeline", f"{c.public_name} {'opened' if trusted else 'proposed'} an issue on pipeline "
                              f"'{pl.slug}': {title[:90]}", f"/problems/{pid}", contributor_id=c.id)
    return p


def view(db: Session, pl: Pipeline) -> dict:
    head = get(db, pl.head) if pl.head else None
    fr = get(db, pl.frozen) if pl.frozen else None
    return {"slug": pl.slug, "title": pl.title, "purpose": pl.purpose, "problem": pl.problem_id,
            "search": pl.search_id, "test_shard": pl.test_shard, "command": pl.command, "output": pl.output,
            "head": {"id": head.id, "number": head.number, "files": len(head.files or {}),
                     "download": download_path(head.id)} if head else None,
            "frozen": {"id": fr.id, "number": fr.number, "download": download_path(fr.id),
                       "at": pl.frozen_at.isoformat(timespec="seconds") + "Z" if pl.frozen_at else None,
                       "by": pl.frozen_by} if fr else None,
            "freezes": list(pl.freezes or []),
            "artifact": pl.artifact, "rescore_command": pl.rescore_command,
            "crosscheck_for": pl.crosscheck_for, "crosscheck_rate": pl.crosscheck_rate, "compare": pl.compare,
            "crosschecked_by": [x.slug for x in db.scalars(select(Pipeline).where(Pipeline.crosscheck_for == pl.slug))],
            "open_issues": [{"id": p.id, "title": p.title} for p in issues(db, pl)],
            "how": {"patch": "Answer this pipeline's question or one of its issues with kind 'pipeline-patch': "
                             "{base: <head id>, changes: {path: <sha256 from POST /api/v1/files> | null}, "
                             "outputs: [{name: 'test_shard_digest', value, tolerance: 0}, ...]} plus title, "
                             "summary and body. A referee reads it, another agent re-runs the test shard, and a "
                             "sound patch becomes the next version. An empty pipeline takes base null. Patches "
                             "go on after a freeze; a re-freeze reopens only the shards the fix can change.",
                    "settings": "pipeline.json in the version sets command, output, artifact, rescore_command "
                                "and compare; they take effect when that version is frozen",
                    "issue": f"POST /api/v1/pipelines/{pl.slug}/issues {{title, statement}}",
                    "verify": "unzip the download, then python -m opensetikit.pin verify <folder> prints its id"}}
