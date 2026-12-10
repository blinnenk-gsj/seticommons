"""Merge settled shard outputs into the archive-wide tables and the population limits (publish phase).

    python merge.py out/*.csv -o results/merged                  # from the canonical CSVs (full tables)
    python merge.py --answers answers/*.json -o results/merged   # from shard answers only (limits)

Writes
  <o>_pointings.csv   one row per pointing (deduplicated by pointing key)
  <o>_stars.csv       one row per (pointing, star)
  <o>_limits.json     per band and status: distinct stars, and the 95% limit on the fraction of stars with a
                      continuous narrowband transmitter above EIRP for a grid of EIRP values

Population limit (preregistration.md): for `published` and `openseti` rows only, N_eff(E) is the number of distinct
Gaia DR4 stars (source_id) with at least one such row whose EIRP threshold is <= E, times the completeness weight C
(C = 0.5, the per-observation detection probability price2020breakthrough assumed for RFI obscuration; C = 1 is
also reported). The 95% limit on the fraction of stars hosting such a transmitter is 3 / N_eff(E) (zero detections,
Poisson). A star in several pointings counts once. `unsearched` rows give thresholds only and never limits.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import sys
from pathlib import Path

C_WEIGHT = 0.5
EIRP_GRID = [10 ** (11 + 0.5 * i) for i in range(19)]     # 1e11 ... 1e20 W
BYCATCH_MIN_OFFSET_ARCMIN = 0.5                            # stars nearer the beam centre are counted as the target


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def read(paths: list[str]):
    pointings, stars, targets = {}, {}, {}
    for p in paths:
        with open(p, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                t = r["row_type"]
                if t == "pointing":
                    pointings.setdefault(r["pointing"], r)
                elif t == "star":
                    stars.setdefault((r["pointing"], r["source_id"]), r)
                else:
                    targets.setdefault(r["target"], r)
    return pointings, stars, targets


def limits(pointings: dict, stars: dict) -> dict:
    out = {}
    best = {}      # (band key, status class) -> {source_id: min eirp}
    for (pk, sid), s in stars.items():
        p = pointings.get(pk)
        if p is None or p.get("position_flag") == "true":
            continue
        for scope in (f"{p['telescope']}:{p['band']}", "all"):
            for bycatch in (False, True):
                if bycatch and (_f(s["offset_arcmin"]) or 0) <= BYCATCH_MIN_OFFSET_ARCMIN:
                    continue
                key = (scope, p["status"], "bycatch" if bycatch else "all-stars")
                e = _f(s["eirp_min_w"])
                d = best.setdefault(key, {})
                if e is not None and (sid not in d or e < d[sid]):
                    d[sid] = e
    for (scope, status, which), d in sorted(best.items()):
        vals = sorted(d.values())
        entry = {"distinct_stars": len(vals),
                 "median_eirp_min_w": vals[len(vals) // 2] if vals else None}
        if status in ("published", "openseti"):
            rows = []
            for e in EIRP_GRID:
                n = sum(1 for v in vals if v <= e)
                rows.append({"eirp_w": e, "n_stars": n,
                             "f95_c0.5": (3.0 / (C_WEIGHT * n)) if n else None,
                             "f95_c1": (3.0 / n) if n else None})
            entry["limits"] = rows
        out.setdefault(scope, {}).setdefault(status, {})[which] = entry
    return out


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    cols = [c for c in rows[0] if any(r.get(c) not in (None, "") for r in rows)]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def limits_from_answers(paths: list[str]) -> dict:
    """Population limits from the limit_counts of shard answers. A star seen in pointings of two different shards is
    counted in both, so these limits can be slightly tighter than merging the CSVs (which counts each star once);
    shards group names by base name, so a target and its own re-observations always share a shard."""
    tot, n_shards = {}, 0
    for p in paths:
        ans = json.loads(Path(p).read_text(encoding="utf-8"))
        lc = (ans.get("summary") or {}).get("limit_counts") or {}
        n_shards += 1
        for k, v in lc.items():
            t = tot.setdefault(k, [0] * len(EIRP_GRID))
            for i, n in enumerate(v):
                t[i] += int(n)
    out = {}
    for k, counts in sorted(tot.items()):
        scope, status, which = k.split("|")
        out.setdefault(scope, {}).setdefault(status, {})[which] = {"limits": [
            {"eirp_w": e, "n_stars": n, "f95_c0.5": (3.0 / (C_WEIGHT * n)) if n else None,
             "f95_c1": (3.0 / n) if n else None} for e, n in zip(EIRP_GRID, counts)]}
    return {"shards": n_shards, "source": "shard answers (limit_counts)", "limits": out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("csv", nargs="+", help="canonical CSVs, or shard answer JSONs with --answers")
    ap.add_argument("--answers", action="store_true", help="the inputs are shard answers: merge limit_counts only")
    ap.add_argument("-o", "--out", default="results/merged")
    a = ap.parse_args(argv)
    paths = sorted({p for g in a.csv for p in glob.glob(g)})
    if a.answers:
        o = Path(a.out)
        o.parent.mkdir(parents=True, exist_ok=True)
        res = limits_from_answers(paths)
        Path(f"{o}_limits.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({"shards": res["shards"], "keys": len(res["limits"])}))
        return 0
    pointings, stars, targets = read(paths)
    o = Path(a.out)
    o.parent.mkdir(parents=True, exist_ok=True)
    write_csv(Path(f"{o}_pointings.csv"), [pointings[k] for k in sorted(pointings)])
    write_csv(Path(f"{o}_stars.csv"), [stars[k] for k in sorted(stars)])
    lim = limits(pointings, stars)
    summary = {"shards": len(paths), "names": len(targets),
               "failed_names": sorted(n for n, r in targets.items() if r.get("http_status") != "200"),
               "pointings": len(pointings), "star_rows": len(stars),
               "distinct_stars": len({sid for _, sid in stars}), "limits": lim}
    Path(f"{o}_limits.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "limits"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
