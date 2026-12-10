"""Build the frozen reference sample of the latent space (run once, before any shard; the output is part of the pipeline).

For each model, the reference is every gaiadr4.vari_unsupervised row of that model whose source_id is divisible by a
fixed number: 479 for VADE_FAINT (about 199,000 rows of 95.4 million) and 67 for VADE_BRIGHT (about 96,600 of 6.47
million). source_id modulo a prime is a deterministic, sky-uniform random subset. The rows are fetched once with
one TAP query per model and stored as text so the pipeline can carry them (pipeline files are text: the platform
normalises line endings):

  reference/<MODEL>.meta.json   counts, the per-dimension quantisation, the per-dimension median latent error and
                                the sha256 of the decoded arrays
  reference/<MODEL>_<nn>.b64    zlib-compressed, base64-encoded data in chunks of at most 900,000 characters:
                                delta-encoded source_ids (int64) then latent coordinates quantised to uint16 per
                                dimension (step = range / 65535, below 1e-3 of the typical latent error)

    python build_reference.py                 # live TAP queries (about 150 MB of CSV)
    python build_reference.py --check         # decode and verify the stored reference
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vudata   # noqa: E402
from opensetikit import sky   # noqa: E402

REF_DIR = HERE / "reference"
MODULUS = {"VADE_FAINT": 479, "VADE_BRIGHT": 67}
CHUNK = 900_000


ROW_LIMIT = 50_000   # anonymous TAP jobs return at most 50,000 rows (seen 2026-12-09): query per level-1 pixel


def adql(model: str, pixel: int | None = None) -> str:
    where = "" if pixel is None else " AND " + sky.adql_where(sky.spec_for(1, pixel))
    return ("SELECT source_id, latent_coordinates, latent_coordinates_error FROM gaiadr4.vari_unsupervised "
            f"WHERE model_name = '{model}' AND MOD(source_id, {MODULUS[model]}) = 0" + where)


def fetch(model: str) -> list[dict]:
    rows = []
    for pixel in range(sky.n_pixels(1)):
        part = vudata.tap_query(adql(model, pixel), timeout=1800)
        if len(part) >= ROW_LIMIT:
            raise RuntimeError(f"{model} pixel {pixel}: {len(part)} rows, at the TAP row limit")
        rows += part
        print(f"  {model} level-1 pixel {pixel}: {len(part)} rows", flush=True)
    return rows


def arrays_sha(sid: np.ndarray, q: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(sid, dtype="<i8").tobytes())
    h.update(np.ascontiguousarray(q, dtype="<u2").tobytes())
    return h.hexdigest()


def build(model: str) -> dict:
    t0 = time.time()
    rows = fetch(model)
    sid = np.array([int(r["source_id"]) for r in rows], dtype=np.int64)
    lat = np.array([vudata.parse_array(r["latent_coordinates"]) for r in rows], dtype=np.float64)
    err = np.array([vudata.parse_array(r["latent_coordinates_error"]) for r in rows], dtype=np.float64)
    meta = write(model, sid, lat, err, REF_DIR, adql(model) + " (one query per HEALPix level-1 pixel)")
    print(f"{model}: {meta['n']} rows in {meta['n_chunks']} chunks, {time.time() - t0:.0f} s", flush=True)
    return meta


def write(model: str, sid, lat, err, ref_dir: Path, query: str) -> dict:
    """Encode a reference sample as text files in ref_dir (see the module docstring)."""
    o = np.argsort(sid, kind="stable")
    sid, lat, err = sid[o], np.asarray(lat, dtype=np.float64)[o], np.asarray(err, dtype=np.float64)[o]
    if len(np.unique(sid)) != len(sid):
        raise RuntimeError("duplicate source_id in the reference")
    lo = lat.min(0)
    step = (lat.max(0) - lo) / 65535.0
    step[step == 0] = 1.0
    q = np.rint((lat - lo) / step).astype(np.uint16)
    med_err = np.median(err, axis=0)
    payload = zlib.compress(np.diff(sid, prepend=0).astype("<i8").tobytes() + q.astype("<u2").tobytes(), 9)
    text = base64.b64encode(payload).decode("ascii")
    ref_dir.mkdir(parents=True, exist_ok=True)
    for old in ref_dir.glob(f"{model}_*.b64"):
        old.unlink()
    chunks = [text[i:i + CHUNK] for i in range(0, len(text), CHUNK)]
    for i, c in enumerate(chunks):
        lines = [c[j:j + 100] for j in range(0, len(c), 100)]
        (ref_dir / f"{model}_{i:02d}.b64").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    meta = {"model": model, "modulus": MODULUS[model], "n": int(len(sid)), "n_chunks": len(chunks),
            "lo": [float(x) for x in lo], "step": [float(x) for x in step],
            "median_error": [float(x) for x in med_err], "sha256": arrays_sha(sid, q),
            "query": query, "built": time.strftime("%Y-%m-%d"),
            "max_quantisation_error": float(np.abs(lo + q * step - lat).max())}
    (ref_dir / f"{model}.meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8", newline="\n")
    return meta


def load(model: str, ref_dir: Path = REF_DIR):
    """(source_id int64 sorted, latent float64 (n,18), meta). Raises if the sha256 does not match."""
    meta = json.loads((ref_dir / f"{model}.meta.json").read_text(encoding="utf-8"))
    text = "".join((ref_dir / f"{model}_{i:02d}.b64").read_text(encoding="ascii").replace("\n", "").replace("\r", "")
                   for i in range(meta["n_chunks"]))
    raw = zlib.decompress(base64.b64decode(text))
    n = meta["n"]
    sid = np.cumsum(np.frombuffer(raw[:8 * n], dtype="<i8")).astype(np.int64)
    q = np.frombuffer(raw[8 * n:], dtype="<u2").reshape(n, vudata.N_LATENT)
    if arrays_sha(sid, q) != meta["sha256"]:
        raise RuntimeError(f"reference {model} does not match its sha256: the pipeline files are damaged")
    lat = np.asarray(meta["lo"]) + q.astype(np.float64) * np.asarray(meta["step"])
    return sid, lat, meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--model", choices=vudata.MODELS, action="append")
    a = ap.parse_args(argv)
    for m in a.model or vudata.MODELS:
        if a.check:
            sid, lat, meta = load(m)
            print(f"{m}: {len(sid)} rows, sha256 ok")
        else:
            build(m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
