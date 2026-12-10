"""Set the outlier thresholds from calibration-mode shard outputs (the calibration phase).

Every shard run with `search.py --mode calibrate` writes a canonical CSV of cumulative counts: for each model, the
number of sources and, on a fixed grid of score edges (search.CAL_EDGES), how many have S >= edge and how many have
the perturbed score S' >= edge. This script adds the counts over all given shards and sets, per model,

    S_CUT      = the smallest grid edge t with  n(S >= t)  <= TOP_FRACTION * n_model
    S_CUT_PERT = the smallest grid edge t with  n(S' >= t) <= TOP_FRACTION * n_model

(pre-registered rule; the grid step is 0.005 dex, about 1.2%). It also reports whether the screening floor was low
enough (the count at the floor must be at least 10 times the target count) and the per-shard spread of the
outlier fraction at the chosen thresholds.

    python calibrate.py out/*.csv -o results/calibration.json
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402


def read(path: Path) -> dict:
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            m, kind = r["model"], r["kind"]
            d = out.setdefault(m, {"n": 0, "S": {}, "S_pert": {}})
            if kind == "n":
                d["n"] = int(r["count"])
            else:
                d[kind][float(r["edge"])] = int(r["count"])
    return out


def threshold(counts: dict, n: int, frac: float, floor: float) -> tuple[float | None, int]:
    """Smallest edge at or above the screening floor (below it the counts are incomplete) with count <= target."""
    target = frac * n
    for t in sorted(e for e in counts if e >= floor):
        if counts[t] <= target:
            return t, counts[t]
    return None, 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--output", default="results/calibration.json")
    a = ap.parse_args(argv)
    paths = sorted({p for g in a.files for p in glob.glob(g)})
    shards = {Path(p).stem: read(Path(p)) for p in paths}
    total = {}
    for sh in shards.values():
        for m, d in sh.items():
            t = total.setdefault(m, {"n": 0, "S": {}, "S_pert": {}})
            t["n"] += d["n"]
            for kind in ("S", "S_pert"):
                for e, c in d[kind].items():
                    t[kind][e] = t[kind].get(e, 0) + c
    res = {"shards": len(shards), "top_fraction": search.TOP_FRACTION, "models": {}}
    for m, t in sorted(total.items()):
        floor = min(search.CAL_FLOOR[m], search.S_CUT[m])
        pfloor = min(search.CAL_FLOOR[m], search.S_CUT_PERT[m])
        s_cut, n_s = threshold(t["S"], t["n"], search.TOP_FRACTION, floor)
        p_cut, n_p = threshold(t["S_pert"], t["n"], search.TOP_FRACTION, pfloor)
        at_floor = max((c for e, c in t["S"].items() if e >= floor), default=0)
        per_shard = [sh[m]["S"].get(s_cut, 0) / sh[m]["n"] for sh in shards.values() if m in sh and sh[m]["n"]]
        res["models"][m] = {
            "n": t["n"], "S_CUT": s_cut, "n_above_S_CUT": n_s, "S_CUT_PERT": p_cut, "n_above_S_CUT_PERT": n_p,
            "target_count": round(search.TOP_FRACTION * t["n"], 1),
            "count_at_floor": at_floor, "floor_ok": at_floor >= 10 * search.TOP_FRACTION * t["n"],
            "fraction_quantiles_per_shard": [round(x, 8) for x in
                                             sorted(per_shard)[:: max(1, len(per_shard) // 10)]],
            "S_counts": {f"{e:g}": c for e, c in sorted(t["S"].items()) if c},
            "S_pert_counts": {f"{e:g}": c for e, c in sorted(t["S_pert"].items()) if c},
        }
        print(f"{m}: n={t['n']}, S_CUT={s_cut} ({n_s} above), S_CUT_PERT={p_cut} ({n_p} above), "
              f"floor count {at_floor} ({'ok' if res['models'][m]['floor_ok'] else 'TOO HIGH: lower CAL_FLOOR'})")
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
