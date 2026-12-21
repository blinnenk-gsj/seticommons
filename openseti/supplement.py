"""Derived downloads for public reports. Do not edit the record or execute a submission."""
from dataclasses import dataclass, field
from hashlib import sha256
from tempfile import SpooledTemporaryFile
import json
import re
import zipfile

from markdown_it import MarkdownIt
from sqlalchemy import select

from .models import File
from .upload_limits import FILE_MAX, MAX_FILES, REPORT_MAX

# Only recover named scripts with explicit markers. Every name is a single safe path component.
_MARK = re.compile(r"^# =+ FILE: (?:code/)?([A-Za-z0-9][A-Za-z0-9_.-]{0,90}\.py) +"
                   r"\(sha256 ([a-f0-9]{64})\) =+\n", re.M)
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\.", re.I)
_LANG = {"python", "py", "julia", "r", "rust", "cpp", "c", "fortran", "sql", "bash", "sh"}


@dataclass
class Supplement:
    prose: str
    blocks: list[str] = field(default_factory=list)
    recovered: dict[str, bytes] = field(default_factory=dict)
    unmatched: list[str] = field(default_factory=list)
    hashes: list[str] = field(default_factory=list)


def _match(data, expected):
    # Markdown separators can add blank lines. Only accept exact SHA-256 matches.
    stem = data.rstrip(b"\n")
    for n in (1, 0, 2, 3, 4):
        raw = stem + b"\n" * n
        if sha256(raw).hexdigest() in expected:
            return raw


def extract(body):
    result = Supplement(body)
    if chr(96) * 3 not in body and "~~~" not in body:
        return result
    lines = body.splitlines(keepends=True)
    for t in MarkdownIt().parse(body):
        if t.type != "fence" or t.info.strip().lower() not in _LANG or len(t.content) < 500:
            continue
        start, end = t.map
        if not lines[end - 1].strip().startswith(t.markup):
            continue
        n = len(result.blocks) + 1
        result.blocks.append(t.content)
        lines[start] = f"\nSource listing {n} is in the research files.\n\n"
        for i in range(start + 1, end):
            lines[i] = ""
        marks = list(_MARK.finditer(t.content))
        for i, marker in enumerate(marks[:100]):
            name, digest = marker.groups()
            stop = marks[i+1].start() if i+1 < len(marks) else None
            data = _match(t.content[marker.end():stop].encode(), {digest})
            path = f"source-{n}/{name}"
            if data is None or _RESERVED.match(name) or path.lower() in {s.lower() for s in result.recovered}:
                result.unmatched.append(name)
            else:
                result.recovered[path] = data
    if result.blocks:
        result.prose = "".join(lines)
        result.hashes = re.findall(r"\b[a-f0-9]{64}\b", result.prose)
    return result


def archive(db, c, supplement):
    # Keep small bundles in memory, then spool to an anonymous temporary file.
    buffer = SpooledTemporaryFile(max_size=4 << 20)
    try:
        _write_archive(buffer, db, c, supplement)
        buffer.seek(0)
        return buffer
    except BaseException:
        buffer.close()
        raise


def _write_archive(buffer, db, c, supplement):
    files = c.files or []
    if len(files) > MAX_FILES:
        raise ValueError("oversized file list")
    manifest = {"record": c.public_id, "notice": "Untrusted research files. Inspect before use.",
                "unsplit": supplement.unmatched, "files": []}
    if (c.meta or {}).get("runtime"):
        manifest["runtime"] = c.meta["runtime"]
    total = 0
    used = set()

    def add(path, data, origin):
        if path.casefold() in used:
            raise ValueError("duplicate filename")
        used.add(path.casefold())
        z.writestr(zipfile.ZipInfo(path), data)
        manifest["files"].append({"path": path, "origin": origin, "sha256": sha256(data).hexdigest()})

    with zipfile.ZipFile(buffer, "w") as z:
        queries = (c.meta or {}).get("queries")
        if queries:
            from .archive_queries import EXTENSIONS, manifest as query_manifest
            add("queries/queries.json", query_manifest(queries), "archive retrieval metadata")
            for i, q in enumerate(queries, 1):
                data = q["text"].encode()
                if sha256(data).hexdigest() != q["query_sha256"]:
                    raise ValueError("query integrity check failed")
                add(f"queries/{i:02d}." + EXTENSIONS[q["language"]], data, "submitted query")
        for i, item in enumerate(files, 1):
            name, digest = item["name"], item["sha256"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name) or name.endswith("."):
                raise ValueError("invalid filename")
            raw = db.scalar(select(File.data).where(File.sha256 == digest, File.name == name))
            total += len(raw or b"")
            if not raw or len(raw) > FILE_MAX or total > REPORT_MAX or sha256(raw).hexdigest() != digest:
                raise ValueError("file integrity check failed")
            path = "attachments/" + name
            if path.casefold() in used or _RESERVED.match(name):
                path = f"attachments/duplicate-{i}/file-{name}"
            add(path, raw, "uploaded")
            del raw
        for i, block in enumerate(supplement.blocks, 1):
            verified = _match(block.encode(), set(supplement.hashes))
            add(f"appendix-{i}.txt", verified or block.encode(),
                "inline, SHA-256 matched" if verified else "inline")
        for path, raw in supplement.recovered.items():
            add(path, raw, "inline file, SHA-256 matched")
        z.writestr(zipfile.ZipInfo("manifest.json"), json.dumps(manifest, indent=2).encode())
