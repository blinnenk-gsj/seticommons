"""Set the beacon search's thresholds from the calibration shards, by the rule fixed in preregistration.md.

Input: the canonical shard outputs (out/<shard>.csv) of the calibration phase: 200 shards, the shard list sorted
as strings, keys number 0, 26, 52, ... (every 26th of 5225), run with `search.py --calibration` (the same pipeline;
it lists no candidates). Each CSV holds every short-timescale source and a fixed 10% control set of the file's other
sources, with the flash statistics for brightening events and for the mirror (the same test on dimming events).

The rule (preregistration.md, "Calibration"):
  * N_total = projected number of sample sources in the whole search (sample per calibration shard x 5225).
  * Z_REPEAT: the smallest of 15, 20, 30, 50 for which the projected number of mirror repeating flashes in the
    sample (n_neg_flash_rep >= 2) is <= 10.
  * Z_SINGLE: the smallest of 100, 200, 500, 1000 for which (a) the projected number of single-flash candidates in
    the sample (z_flash >= Z_SINGLE) is <= VET_BUDGET and (b) the projected number of mirror single flashes is <= 10.
  * ZF_CUT: the smallest of 6, 7, 8, 10 for which the control rate of z_fold >= ZF_CUT, projected on N_total, is
    <= 10.
  If no value meets a condition the largest is used, and the expected false count is published with the result.

Usage: python calibrate.py out/ -o results/calibration.json [--shards 5225] [--budget 2000]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

VET_BUDGET = 2000
N_SHARDS = 5225
REPEAT_STEPS = (15.0, 20.0, 30.0, 50.0)
SINGLE_STEPS = (100.0, 200.0, 500.0, 1000.0)
FOLD_STEPS = (6.0, 7.0, 8.0, 10.0)
MAX_FALSE = 10


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load(folder: Path) -> tuple[list[dict], list[str]]:
    rows, shards = [], []
    for p in sorted(Path(folder).glob("*.csv")):
        shards.append(p.stem)
        with open(p, newline="", encoding="utf-8") as fh:
            rows += list(csv.DictReader(fh))
    return rows, shards


def is_sample(r):
    return (r["role"] == "vst" and r["z_flash"] != "" and r["astrometry_ok"] == "true"
            and not r["excluded_class"])


def calibrate(rows: list[dict], n_cal_shards: int, n_shards: int = N_SHARDS, budget: int = VET_BUDGET) -> dict:
    sample = [r for r in rows if is_sample(r)]
    control = [r for r in rows if r["role"] == "control" and r["z_flash"] != ""]
    scale = n_shards / max(n_cal_shards, 1)
    n_total = len(sample) * scale

    out = {"n_calibration_shards": n_cal_shards, "n_sample": len(sample), "n_control": len(control),
           "projected_sample_total": round(n_total), "budget": budget, "steps": {}}
    # repeating flashes at level zr: the second-strongest clean flash (z_flash2, another transit) >= zr
    rep = {}
    for zr in REPEAT_STEPS:
        k_m = sum(1 for r in sample if f(r["z_neg_flash2"]) >= zr)
        k_p = sum(1 for r in sample if f(r["z_flash2"]) >= zr)
        rep[zr] = {"sample_repeat": k_p, "mirror_repeat": k_m, "projected_mirror": k_m * scale,
                   "projected_candidates": k_p * scale}
    single = {}
    for zs in SINGLE_STEPS:
        k_p = sum(1 for r in sample if f(r["z_flash"]) >= zs)
        k_m = sum(1 for r in sample if f(r["z_neg_flash"]) >= zs)
        single[zs] = {"sample_single": k_p, "mirror_single": k_m, "projected_candidates": k_p * scale,
                      "projected_mirror": k_m * scale}
    fold = {}
    for zf in FOLD_STEPS:
        k_c = sum(1 for r in control if (f(r["z_fold"]) or 0) >= zf)
        rate = k_c / len(control) if control else 0.0
        fold[zf] = {"control_pulse": k_c, "control_rate": rate, "projected_false": rate * n_total}
    out["steps"] = {"repeat": {str(k): v for k, v in rep.items()}, "single": {str(k): v for k, v in single.items()},
                    "fold": {str(k): v for k, v in fold.items()}}
    choose = lambda steps, ok: next((s for s in steps if ok(s)), steps[-1])   # noqa: E731
    out["Z_REPEAT"] = choose(REPEAT_STEPS, lambda s: rep[s]["projected_mirror"] <= MAX_FALSE)
    out["Z_SINGLE"] = choose(SINGLE_STEPS, lambda s: single[s]["projected_candidates"] <= budget
                             and single[s]["projected_mirror"] <= MAX_FALSE)
    out["ZF_CUT"] = choose(FOLD_STEPS, lambda s: fold[s]["projected_false"] <= MAX_FALSE)
    out["met"] = {"repeat": rep[out["Z_REPEAT"]]["projected_mirror"] <= MAX_FALSE,
                  "single": single[out["Z_SINGLE"]]["projected_candidates"] <= budget
                  and single[out["Z_SINGLE"]]["projected_mirror"] <= MAX_FALSE,
                  "fold": fold[out["ZF_CUT"]]["projected_false"] <= MAX_FALSE}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="folder with the calibration shards' canonical CSVs")
    ap.add_argument("-o", "--out", default="results/calibration.json")
    ap.add_argument("--shards", type=int, default=N_SHARDS, help="shards in the whole search")
    ap.add_argument("--budget", type=int, default=VET_BUDGET, help="vetting budget for single flashes")
    a = ap.parse_args(argv)
    rows, shards = load(Path(a.folder))
    res = calibrate(rows, len(shards), a.shards, a.budget)
    res["shard_keys"] = shards
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("n_calibration_shards", "n_sample", "n_control", "projected_sample_total",
                                          "Z_REPEAT", "Z_SINGLE", "ZF_CUT", "met")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
