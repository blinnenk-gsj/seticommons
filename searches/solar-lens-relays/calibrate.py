"""False-link calibration: how often does the linker join unrelated detections into a "track-following" relay?

Null model: the same data, the same code, but the parallax is computed with the Sun's position shifted in time by
SHIFTS days (the relay would then follow a loop no real object on that sky follows at those dates). Every link
found under a shifted model is false. The pooled rate of false links per shard and archive sets the expectation
for the real search (preregistration.md, "Calibration").

    python calibrate.py --shard s02-Barnard-s-Star --input cache -o results/calibration_s02-Barnard-s-Star.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402

SHIFTS = (30, 60, 91, 122, 152, 183, 213, 244, 274, 305, 335)   # days; 0 is the real model


def calibrate(key: str, folder: Path, shifts=SHIFTS, archives_on=("vlass", "ps1", "skymapper", "cat")) -> dict:
    out = {"shard": key, "shifts_days": list(shifts), "per_shift": []}
    for s in shifts:
        inp = search.Inputs(folder, key)
        inp.allow_missing = True
        t0 = time.time()
        rows, cands, n_in, spec, _ = search.run_shard(key, inp, sun_shift_days=float(s), archives_on=archives_on)
        per = {"shift_days": s, "seconds": round(time.time() - t0, 1), "links": {}, "candidates": {}, "on_track": {},
               "single": {}}
        for r in rows:
            a = r["archive"]
            if r["kind"] == "link":
                per["links"][a] = per["links"].get(a, 0) + 1
                if r.get("cls") == "track_following":
                    per["candidates"][a] = per["candidates"].get(a, 0) + 1
            elif r["kind"] == "detection":
                per["on_track"][a] = per["on_track"].get(a, 0) + 1
                if r.get("cls") in ("single_night", "single_epoch"):
                    per["single"][a] = per["single"].get(a, 0) + 1
        out["per_shift"].append(per)
        print(json.dumps(per), flush=True)
    n = len(shifts)
    tot, totc = {}, {}
    for p in out["per_shift"]:
        for a, k in p["links"].items():
            tot[a] = tot.get(a, 0) + k
        for a, k in p["candidates"].items():
            totc[a] = totc.get(a, 0) + k
    out["false_links_per_null"] = {a: k / n for a, k in tot.items()}
    out["false_links_total"] = sum(tot.values())
    out["false_candidates_per_null"] = {a: k / n for a, k in totc.items()}
    out["false_candidates_total"] = sum(totc.values())
    # 95% upper limit on the mean false-link count per shard when none is seen: 3 / n
    out["upper95_false_links_per_shard_if_zero"] = round(3.0 / n, 4)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args(argv)
    res = calibrate(a.shard, Path(a.input))
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(f"over {len(SHIFTS)} shifted models: {res['false_links_total']} false links "
          f"({res['false_links_per_null']}), {res['false_candidates_total']} of them track_following "
          f"({res['false_candidates_per_null']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
