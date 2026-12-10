"""Build the offline test fixture (< 1 MB) from the saved inputs of the test shard.

Keeps: optical detections within 60 arcsec of the relay region at their own epoch, every radio catalogue row,
and one VLASS plane with its cutout cropped to the region plus 20 arcsec (the header's CRPIX is shifted to match).
The fixture is a reduced data set with its own digest; it is not the test shard's digest.

    python tests/make_fixture.py --input cache
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import search   # noqa: E402

KEY = "s02-Barnard-s-Star"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    a = ap.parse_args()
    inp = search.Inputs(Path(a.input), KEY)
    spec = search.load_shard(KEY)
    (name, tr), = search.make_tracks(spec)
    store = dict(inp.store)
    for survey, parse_cols in (("ps1", ("ra", "dec", "obsTime")), ("skymapper", ("ra_img", "decl_img", "date"))):
        rows = store.get(survey)
        if not isinstance(rows, list):
            continue
        ra = np.array([float(r[parse_cols[0]]) for r in rows])
        dec = np.array([float(r[parse_cols[1]]) for r in rows])
        mjd = np.array([float(r[parse_cols[2]]) for r in rows])
        xy = tr.plane.project(ra, dec)
        cor = tr.corners(mjd)
        mid = cor.mean(1)
        rad = np.max(np.hypot(cor[..., 0] - mid[:, None, 0], cor[..., 1] - mid[:, None, 1]), axis=1)
        keep = np.hypot(*(xy - mid).T) <= rad + 60.0
        store[survey] = [r for r, k in zip(rows, keep) if k]
        print(survey, len(rows), "->", len(store[survey]))
    # one dated VLASS plane, cropped
    planes = store["vlass_planes"]
    p = next(p for p in planes if p["t0"] is not None)
    store["vlass_planes"] = [p]
    for k in list(store):
        if k.startswith(("hdr:", "sci:", "stamp:")) and p["product"] not in k:
            del store[k]
    arrays = {}
    for k in [k for k in inp.arrays if p["product"] in k and k.startswith("sci:")]:
        h = dict(store[k])
        img = inp.arrays[k]
        from archives import SinWCS
        w = SinWCS(h)
        d = 0.5 * (p["t0"] + p["t1"])
        cor = tr.corners(np.array([d]))[0]
        ra, dec = tr.plane.deproject(cor)
        X, Y = w.world_to_pix(ra, dec)
        m = 20.0 / w.pixscale_arcsec
        x0, x1 = int(max(0, np.floor(X.min() - m))), int(min(img.shape[1], np.ceil(X.max() + m) + 1))
        y0, y1 = int(max(0, np.floor(Y.min() - m))), int(min(img.shape[0], np.ceil(Y.max() + m) + 1))
        arrays[k] = img[y0:y1, x0:x1]
        h["CRPIX1"] = float(h["CRPIX1"]) - x0
        h["CRPIX2"] = float(h["CRPIX2"]) - y0
        h["NAXIS1"], h["NAXIS2"] = x1 - x0, y1 - y0
        store[k] = h
        print(k, img.shape, "->", arrays[k].shape)
    out = HERE / "fixtures"
    out.mkdir(exist_ok=True)
    with gzip.open(out / f"{KEY}.inputs.json.gz", "wt", encoding="utf-8") as f:
        json.dump(store, f, separators=(",", ":"), sort_keys=True)
    np.savez_compressed(out / f"{KEY}.vlass.npz", **arrays)
    # run the pipeline on the fixture and record its digest
    tmp = out / "_run"
    search.main(["--shard", KEY, "--input", str(out), "--out", str(tmp)])
    ans = json.loads((tmp / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    (out / "fixture.json").write_text(json.dumps({"shard": KEY, "digest": ans["digest"],
                                                  "n_candidates": ans["n_candidates"],
                                                  "summary": ans["summary"]}, indent=1) + "\n", encoding="utf-8")
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()
    print("fixture bytes:", sum(f.stat().st_size for f in out.iterdir()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
