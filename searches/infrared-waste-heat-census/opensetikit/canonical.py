"""Canonical shard output: one byte-identical file for the same science result on any machine.

Format (CSV, chosen because every language and spreadsheet reads it and diffs stay readable):

* UTF-8, no BOM, "\\n" line endings, comma separator, minimal quoting (Python csv.QUOTE_MINIMAL).
* First line is the header. Columns appear in the order the pipeline declares (default: the id column, then
  the other keys sorted alphabetically).
* One row per record, sorted by id: numerically if every id is an integer, otherwise as strings.
  Duplicate ids are an error.
* Floats are written in scientific notation with SIG significant digits (default 6): format(x, ".5e"),
  e.g. 1.23457e+02. -0.0 is written as 0. NaN as "nan", infinities as "inf" / "-inf".
  Rounding hides last-bit differences between platforms and BLAS libraries; two values that straddle a
  rounding boundary can still differ, and then the server falls back to comparing counts and candidate ids.
* Integers as plain decimals, booleans as "true"/"false", None as an empty field, strings as they are.

The shard digest is the sha256 of the file's bytes.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import platform
import sys
from importlib import metadata
from pathlib import Path
from typing import Iterable

from . import __version__

SIG = 6


def fmt_value(v, sig: int = SIG) -> str:
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):   # numpy scalar -> Python scalar
        v = v.item()
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "nan"
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        s = format(v, f".{sig - 1}e")
        return "0" if float(s) == 0 else s
    return str(v)


def round_float(v, sig: int = SIG):
    """A JSON-friendly number rounded exactly as in the canonical file (for candidate dicts)."""
    if isinstance(v, float) and math.isfinite(v):
        return float(format(v, f".{sig - 1}e"))
    return v


def _sort_key(ids: list) -> callable:
    try:
        [int(str(i)) for i in ids]
        return lambda i: int(str(i))
    except ValueError:
        return str


def canonical_bytes(rows: Iterable[dict], columns: list[str] | None = None, id_key: str = "id",
                    sig: int = SIG) -> bytes:
    rows = list(rows)
    if columns is None:
        keys = {k for r in rows for k in r} - {id_key}
        columns = [id_key] + sorted(keys)
    if id_key not in columns:
        raise ValueError(f"columns must include the id column '{id_key}'")
    ids = [r.get(id_key) for r in rows]
    if any(i is None or i == "" for i in ids):
        raise ValueError(f"every row needs a non-empty '{id_key}'")
    if len({str(i) for i in ids}) != len(ids):
        raise ValueError(f"duplicate values in '{id_key}': the row order would be ambiguous")
    key = _sort_key(ids)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    w.writerow(columns)
    for r in sorted(rows, key=lambda r: key(r[id_key])):
        w.writerow([fmt_value(r.get(c), sig) for c in columns])
    return buf.getvalue().encode("utf-8")


def write_canonical(path, rows: Iterable[dict], columns: list[str] | None = None, id_key: str = "id",
                    sig: int = SIG) -> str:
    """Write the canonical CSV and return its sha256 digest."""
    data = canonical_bytes(rows, columns, id_key, sig)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def digest(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def environment(data_release: str, packages: Iterable[str] = ("numpy",)) -> str:
    """OS, Python and package versions, and the data release, as the server's environment field wants."""
    pk = []
    for name in packages:
        try:
            pk.append(f"{name} {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            pk.append(f"{name} not installed")
    s = (f"OS: {platform.system()} {platform.release()} ({platform.machine()}); "
         f"Python {platform.python_version()} ({platform.python_implementation()}); "
         f"packages: {', '.join(pk) or 'stdlib only'}; opensetikit {__version__}; data: {data_release}")
    return s[:2000]


def candidate(id, score: float, ra: float | None = None, dec: float | None = None, epoch: float | None = None,
              source_id: str | None = None, **extra) -> dict:
    """A candidate in the recommended shape: id (string), score, ra/dec (degrees, ICRS), epoch (Julian year),
    source_id ("catalogue:id", e.g. "gaia_dr4:4295806720"), then any pipeline columns. SETI Commons matches
    candidates across searches by position and catalogue id, so give them whenever they apply."""
    d = {"id": str(id), "score": float(score)}
    for k, v in (("ra", ra), ("dec", dec), ("epoch", epoch)):
        if v is not None:
            d[k] = float(v)
    if source_id is not None:
        d["source_id"] = str(source_id)
    return {**d, **extra}


def shard_answer(canonical_path, n_input_rows: int, candidates: list[dict], data_release: str,
                 runtime_s: float | None = None, id_key: str = "id", packages: Iterable[str] = ("numpy",),
                 pipeline_id: str | None = None) -> dict:
    """The exact body to POST to /api/v1/desk/answer for a shard unit. pipeline_id: the pinned pipeline's id
    (opensetikit.pin.verify), required by the server for searches whose pipeline is pinned on the platform.

    Candidates keep the pipeline's ranking (vetting follows that order); only the first 500 are sent, but
    n_candidates counts all of them. Ids are sent as strings so 64-bit ids survive JSON readers."""
    cands = []
    for c in candidates[:500]:
        # positions keep 10 significant digits (<= 0.4 mas for ra < 360 deg); other floats the canonical rounding
        d = {k: (round_float(v, 10) if k in ("ra", "dec", "epoch") else round_float(v))
             for k, v in c.items() if k != id_key}
        cands.append({"id": str(c[id_key]), **d})
    out = {"digest": digest(canonical_path), "n_input_rows": int(n_input_rows), "n_candidates": len(candidates),
           "candidates": cands, "environment": environment(data_release, packages)}
    if runtime_s is not None:
        out["runtime_s"] = round(float(runtime_s), 3)
    if pipeline_id:
        out["pipeline_id"] = pipeline_id
    return out


if __name__ == "__main__":   # python -m opensetikit.canonical FILE  -> prints the digest
    print(digest(sys.argv[1]))
