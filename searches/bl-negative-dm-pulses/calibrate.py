"""False-candidate rate of the negative-DM pulse search on channel-scrambled data.

Permuting the channel order of a segment (a fixed random permutation per trial) destroys every true dispersion
sweep, of either sign, while keeping each channel's noise, bandpass and RFI. Whatever still passes the candidate
tests after scrambling is a false candidate made by noise and RFI. Each trial runs the full pre-registered
detection (search.process) on the scrambled segment.

    python calibrate.py --shard bl57457_48006_0003-1 --input dev_cache -k 4 -o results/calibration_<shard>.json
    python calibrate.py --shard {shard} -k 2 --out out      # calibration-phase shard: live fetch, canonical output

The pre-registration fixes how the result sets SNR_CUT (calibration phase, preregistration.md). As a distributed
calibration search, each shard writes out/<shard>.csv (one canonical row per permutation) and out/<shard>.answer.json.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import bldata   # noqa: E402
import search   # noqa: E402

SEED = 20261209
CUTS = (8.0, 9.0, 10.0, 12.0, 15.0)


def poisson_upper(k: int, cl: float = 0.95) -> float:
    """Upper limit on a Poisson mean after observing k events (exact, by bisection)."""
    def cdf(lam):
        return sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k + 1))
    lo, hi = 0.0, 10.0 + 5 * k
    for _ in range(100):
        mid = (lo + hi) / 2
        if cdf(mid) > 1 - cl:
            lo = mid
        else:
            hi = mid
    return hi


def trial(seg, scan, X, perm) -> list[dict]:
    rows, _ = search.process(seg, scan, X=X, chan_perm=perm)
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with the saved segment (search.py --save-input); default: fetch live")
    ap.add_argument("-k", type=int, default=4, help="channel permutations")
    ap.add_argument("-o", help="summary JSON file")
    ap.add_argument("--out", help="folder for the canonical CSV and shard answer (calibration-phase shards)")
    a = ap.parse_args(argv)
    t_begin = time.time()
    scan, k = search.scan_row(a.shard)
    seg = bldata.load_segment(a.input, a.shard) if a.input else search.fetch(a.shard, scan, k)
    X = bldata.decode(seg["meta"], seg["blob"], search.DS)
    rng = np.random.default_rng(SEED)
    res = []
    t0 = time.time()
    for i in range(a.k):
        perm = rng.permutation(X.shape[1])
        rows = trial(seg, scan, X, perm)
        row = {"trial": i, "n_clusters": len(rows)}
        for cls in ("negative", "excess"):
            sel = [r for r in rows if r["cls"] == cls]
            row[f"{cls}_max_snr"] = max((r["snr"] for r in sel), default=None)
            for cut in CUTS:
                row[f"{cls}_cand_{cut:g}"] = sum(1 for r in sel if r["candidate"] and r["snr"] >= cut)
                row[f"{cls}_above_{cut:g}"] = sum(1 for r in sel if r["snr"] >= cut)
        res.append(row)
        print(json.dumps(row), f"{time.time() - t0:.0f} s", flush=True)
    summary = {}
    for cut in CUTS:
        nf = sum(r[f"negative_cand_{cut:g}"] + r[f"excess_cand_{cut:g}"] for r in res)
        summary[f"{cut:g}"] = {"false_candidates": nf, "trials": a.k,
                               "rate_per_shard": nf / a.k, "upper95_per_shard": poisson_upper(nf) / a.k}
    out = {"shard": a.shard, "seed": SEED, "permutations": a.k, "trials": res, "by_cut": summary,
           "note": "channel-scrambled segments; candidates = negative or excess clusters passing every test"}
    if a.o:
        Path(a.o).parent.mkdir(parents=True, exist_ok=True)
        Path(a.o).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    if a.out:
        path = Path(a.out) / f"{a.shard}.csv"
        cols = ["trial"] + sorted(c for c in res[0] if c != "trial")
        canonical.write_canonical(path, res, cols, id_key="trial")
        ans = canonical.shard_answer(path, len(res), [], f"{search.DATA_RELEASE}; {scan['url']} segment {k}; "
                                     f"channel-scrambled, seed {SEED}", runtime_s=time.time() - t_begin,
                                     id_key="id", packages=("numpy", "h5py", "lz4"))
        ans["summary"] = {"permutations": a.k, "false_candidates_snr8": summary["8"]["false_candidates"]}
        (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
