"""Threshold calibration for the ZTF grey-dip search: the false-grey-dip rate on epoch-scrambled light curves.

Every scored star's light curve is scrambled K times: within each ZTF object (one field, CCD quadrant and
filter) the fluxes and errors are permuted over that object's epochs, so the epoch times, the band of each epoch
and each object's zero point stay where they are, while any real dip is destroyed and every outlier is kept.
Each scrambled light curve goes through the dip test and the greyness test (the fold test, the slow-fade cut and
the common-exposure test are skipped: they can only remove dips, so the count is conservative). The number of
scrambled light curves that would be grey candidates bounds the false-grey-dip probability per star.

Stars whose real light curve the search already flags as periodic (the fold test) are left out: scrambling the
eclipses of an eclipsing binary puts real, grey eclipse epochs next to each other, which the fold test on the real
light curve would have removed. On the first (API) test shard 3 stars were left out; two of them, catalogued
variables with periodic eclipses, gave all 12 grey dips in 25600 scrambles when they were included.

    python calibrate.py --shard ztf000626-c12 -k 200 -o results/calibration_ztf000626-c12.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import search   # noqa: E402

TARGET = 1e-8          # false grey dips per star (the problem's acceptance criterion)
SEED = 20261207
Z_LEVELS = (12.0, 15.0, 20.0, 30.0)


def poisson_upper(k: int, cl: float = 0.95) -> float:
    """Upper limit on a Poisson mean after observing k events."""
    lo, hi = 0.0, 10.0 + 10 * k
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if 1.0 - search.poisson_sf(k + 1, mid) > 1 - cl:
            lo = mid
        else:
            hi = mid
    return hi


def scramble(curve: dict, rng: np.random.Generator) -> dict:
    c = dict(curve)
    flux, ferr = curve["flux"].copy(), curve["ferr"].copy()
    for o in np.unique(curve["oid"]):
        idx = np.nonzero(curve["oid"] == o)[0]
        p = rng.permutation(idx)
        flux[idx], ferr[idx] = curve["flux"][p], curve["ferr"][p]
    c["flux"], c["ferr"] = flux, ferr
    return c


def calibrate(curves: dict, k: int = 200, seed: int = SEED) -> dict:
    rng = np.random.default_rng(seed)
    counts = {z: {} for z in Z_LEVELS}
    stars = trials = periodic = 0
    for sid in sorted(curves):
        real = search.analyse_star(curves[sid], with_fold=True)
        if real is None:
            continue
        if real["periodic"]:
            periodic += 1
            continue
        stars += 1
        for _ in range(k):
            r = search.analyse_star(scramble(curves[sid], rng), with_fold=False)
            trials += 1
            if r["z_dip"] is None:
                continue
            for z in Z_LEVELS:
                if r["z_dip"] >= z:
                    counts[z][r["colour_class"]] = counts[z].get(r["colour_class"], 0) + 1
    res = {"stars": stars, "left_out_periodic": periodic, "shuffles_per_star": k, "trials": trials, "seed": seed,
           "target_per_star": TARGET, "by_z_cut": {}}
    for z in Z_LEVELS:
        g = counts[z].get("grey", 0)
        res["by_z_cut"][str(z)] = {"classes": counts[z], "grey": g,
                                   "grey_rate_upper95": poisson_upper(g) / trials if trials else None}
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--cache", default="cache")
    ap.add_argument("-k", type=int, default=200, help="scrambles per star")
    ap.add_argument("-o", "--output", default=None)
    a = ap.parse_args(argv)
    t0 = time.time()
    curves, _ = search.load_curves(a.shard, Path(a.cache), offline=True)
    res = calibrate(curves, a.k)
    res.update(shard=a.shard, runtime_s=round(time.time() - t0, 1))
    text = json.dumps(res, indent=1) + "\n"
    if a.output:
        Path(a.output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.output).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
