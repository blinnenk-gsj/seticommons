"""False-flag rate of rule B (periodic top-hat brightenings) on scrambled forced-photometry light curves.

For every object-band of a night with at least B_MIN_PTS forced-photometry points (the night's latest alert per
object, the alert's own quadrant, objects near known Solar System objects skipped), the flux values and their errors
are shuffled together among the epochs (times fixed) K times with a fixed seed. A scrambled light curve keeps the
object's flux distribution, including its real high points, but any period is destroyed. The count of scrambled
light curves that rule B calls periodic_tophat, at Delta BIC > 30 and at the alternative cuts 50 and 80, gives the
false-flag probability per object-band (95% upper limit 3/N when none is found).

Rule C has no threshold to calibrate on scrambles (its cut is a fixed colour limit); calibrate.py also reports how
many C-eligible object-bands pass the ratio cut at 10 and at the alternative 30.

    python calibrate.py --shard ztfa-20260827 --input cache -k 200 -o results/calibration_ztfa-20260827.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alertdata   # noqa: E402
import search   # noqa: E402

SEED = 20261209
CUTS = (30.0, 50.0, 80.0)


def upper95(k: int) -> float:
    """One-sided 95% Poisson upper limit on the mean for k events (exact for k = 0, Wilson-Hilferty otherwise)."""
    if k == 0:
        return 2.996
    m = k + 1
    return m * (1 - 1 / (9 * m) + 1.645 / (3 * m ** 0.5)) ** 3


def object_bands(alerts):
    for a in search.latest_per_object(alerts):
        if not a.get("fp"):
            continue
        s = a["c"].get("ssdistnr")
        if s is not None and 0 <= s <= search.SSO_RADIUS:
            continue
        det, fp = search.light_curves(a)
        for band in (1, 2, 3):
            pts = [p for p in fp if p[1] == band]
            if len(pts) >= search.B_MIN_PTS:
                yield a, det, fp, band, (np.array([p[0] for p in pts]), np.array([p[2] for p in pts]),
                                         np.array([p[3] for p in pts]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-k", type=int, default=200, help="scrambles per object-band")
    ap.add_argument("-o", "--output", required=True)
    args = ap.parse_args(argv)
    alerts = alertdata.load_compact(Path(args.input) / f"{args.shard}.jsonl.gz")
    rng = np.random.default_rng(SEED)
    n_lc = n_scr = n_elig = 0
    false = {c: 0 for c in CUTS}
    real = {c: 0 for c in CUTS}
    c_ratio = {10.0: 0, 30.0: 0}
    n_c = 0
    for a, det, fp, band, (t, f, s) in object_bands(alerts):
        n_lc += 1
        r = search.b_test(t, f, s)
        if r is not None:
            for c in CUTS:
                real[c] += (r["dbic"] or -1e9) > c
        for _ in range(args.k):
            perm = rng.permutation(len(t))
            r = search.b_test(t, f[perm], s[perm])
            n_scr += 1
            if r is None:
                continue
            n_elig += 1
            for c in CUTS:
                false[c] += (r["dbic"] or -1e9) > c
    for a in search.latest_per_object(alerts):
        if not a.get("fp"):
            continue
        det, fp = search.light_curves(a)
        for row in search.rule_c(a, det, fp):
            n_c += 1
            if row["class"] in ("single_band", "other_band_null"):
                for c in c_ratio:
                    c_ratio[c] += row["stat"] >= c
    res = {"shard": args.shard, "seed": SEED, "scrambles_per_object_band": args.k, "object_bands": n_lc,
           "scrambled_light_curves": n_scr, "scrambled_reaching_fit": n_elig,
           "rule_b": {f"dbic>{int(c)}": {"false_flags": false[c], "rate_per_scramble": false[c] / max(n_scr, 1),
                                         "upper95_per_scramble": upper95(false[c]) / max(n_scr, 1),
                                         "real_flags_on_this_night": real[c]} for c in CUTS},
           "rule_c": {"eligible_object_bands": n_c,
                      **{f"other_band_null_and_ratio>={int(c)}": v for c, v in c_ratio.items()}}}
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
