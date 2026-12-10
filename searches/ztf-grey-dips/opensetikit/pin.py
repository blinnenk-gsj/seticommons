"""Pinned pipelines: one id for the exact code every volunteer runs.

A pipeline folder holds MANIFEST.json: the pipeline's name and version and the sha256 of every file that can change
a result (code, pre-registration, shard list, requirements). The pipeline id is the sha256 of the manifest itself,
written canonically (sorted keys, no spaces). Two volunteers who report the same pipeline id ran the same code.

Line endings are normalised before hashing (CRLF becomes LF), so a checkout on Windows gives the same id.

    python -m opensetikit.pin build FOLDER --name NAME --version 1.0 [--include GLOB ...]   # writes MANIFEST.json
    python -m opensetikit.pin verify FOLDER                                               # prints the id or fails

A pinned pipeline calls verify() before it runs and puts the id in its shard answer (pipeline_id); the server
refuses shard answers from any other id.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

MANIFEST = "MANIFEST.json"
DEFAULT_INCLUDE = ("*.py", "opensetikit/*.py", "preregistration.md", "shards.json", "requirements.txt")


class PinError(RuntimeError):
    pass


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def manifest_bytes(m: dict) -> bytes:
    return json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def pipeline_id_of(m: dict) -> str:
    return hashlib.sha256(manifest_bytes(m)).hexdigest()


def collect(folder: Path, include=DEFAULT_INCLUDE) -> list[str]:
    folder = Path(folder)
    out = set()
    for g in include:
        for p in folder.glob(g):
            if p.is_file() and p.name != MANIFEST and "__pycache__" not in p.parts:
                out.add(p.relative_to(folder).as_posix())
    return sorted(out)


def build(folder, name: str, version: str, include=DEFAULT_INCLUDE) -> dict:
    """Write FOLDER/MANIFEST.json and return it with its pipeline id."""
    folder = Path(folder)
    files = collect(folder, include)
    if not files:
        raise PinError("no files matched")
    m = {"name": name, "version": version, "files": {f: file_sha256(folder / f) for f in files}}
    (folder / MANIFEST).write_bytes(manifest_bytes(m) + b"\n")
    return {**m, "pipeline_id": pipeline_id_of(m)}


def load(folder) -> dict:
    p = Path(folder) / MANIFEST
    if not p.exists():
        raise PinError(f"{p} not found: this pipeline is not pinned")
    return json.loads(p.read_text(encoding="utf-8"))


def verify(folder) -> str:
    """The pipeline id, after checking every listed file is present and unchanged. Raises PinError otherwise."""
    folder = Path(folder)
    m = load(folder)
    bad = []
    for f, h in sorted((m.get("files") or {}).items()):
        p = folder / f
        if not p.is_file():
            bad.append(f"{f} (missing)")
        elif file_sha256(p) != h:
            bad.append(f"{f} (changed)")
    if bad:
        raise PinError("pipeline files differ from MANIFEST.json: " + ", ".join(bad)
                       + ". Download the pinned pipeline again; do not edit it.")
    return pipeline_id_of(m)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pin a pipeline folder (build) or check it (verify).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("folder")
    b.add_argument("--name", required=True)
    b.add_argument("--version", required=True)
    b.add_argument("--include", nargs="*", default=list(DEFAULT_INCLUDE))
    v = sub.add_parser("verify")
    v.add_argument("folder")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            m = build(a.folder, a.name, a.version, a.include)
            print(f"{len(m['files'])} files pinned; pipeline_id {m['pipeline_id']}")
        else:
            print(verify(a.folder))
    except PinError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
