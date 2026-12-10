"""Injection-recovery for rules B and C, and the rule A depth, on the real forced photometry of one night.

Hosts are objects of the night whose own-quadrant forced photometry is quiet (rule C: >= 3 points in g and in r;
rule B: >= B_MIN_PTS points in the injected band),
every point within 3 sigma of zero. Their real epochs, errors and noisy fluxes
are kept and a synthetic signal is added:

  C  a single-band flash: constant flux F (AB mag 17-20.5) in g or r for a duration of 1, 3 or 10 days, starting
     uniformly in the host's history; epochs where the injected flux reaches 5 sigma become good detections. The
     object is evaluated as the live replay does, on every night with a detection, with the history up to that
     night; recovered = rule C calls it single_band on at least one of those nights.
  B  a periodic top-hat brightening in g or r: period 0.3, 1 or 3 d, duty cycle 0.05, 0.1 or 0.2, flux at AB mag
     18, 19 or 20, random phase; recovered = rule B calls it periodic_tophat with a period within 2% of the true one.
  A  no injection: the fraction of the night's mapped quadrants whose median 5-sigma limit (diffmaglim) is fainter
     than m, i.e. the chance that a brightening of the difference flux to magnitude m on a monitored window star
     makes an alert.

    python completeness.py --shard ztfa-20260827 --input cache -n 100 -o results
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alertdata   # noqa: E402
import search   # noqa: E402

SEED = 20261209
C_MAGS = (17.0, 18.0, 19.0, 19.5, 20.0, 20.5)
C_DURS = (1.0, 3.0, 10.0)
B_PERIODS = (0.3, 1.0, 3.0)
B_DUTIES = (0.05, 0.1, 0.2)
B_MAGS = (18.0, 19.0, 20.0)
A_MAGS = (18.0, 19.0, 19.5, 20.0, 20.5, 21.0)


def hosts(alerts):
    """[(alert, {band: array of (jd, flux, err)})] for objects whose own-quadrant forced photometry is quiet
    (every point within 3 sigma of zero) in each band kept; a band needs at least 3 points."""
    out = []
    for a in search.latest_per_object(alerts):
        if not a.get("fp"):
            continue
        det, fp = search.light_curves(a)
        bands = {}
        for b in (1, 2):
            arr = np.array([(p[0], p[2], p[3]) for p in fp if p[1] == b]).reshape(-1, 3)
            if len(arr) >= 3 and np.all(np.abs(arr[:, 1] / arr[:, 2]) < 3):
                bands[b] = arr
        if bands:
            out.append((a, bands))
    return out


def inject_c(a, bands, band, flux, t0, dur):
    """Rows of rule C evaluated on every detection night; True if any is single_band."""
    fps, dets = [], []
    for b, arr in bands.items():
        for t, f, s in arr:
            if b == band and t0 <= t <= t0 + dur:
                f = f + flux
                if f / s >= 5:
                    dets.append((t, b, f, s, True))
            fps.append((t, b, f, s))
    if not dets:
        return False, 0
    fps.sort()
    nights = sorted(set(search.night_index([d[0] for d in dets]).tolist()))
    for n in nights:
        t_end = n + search.NIGHT_SHIFT + 1.0
        dd = [d for d in dets if d[0] < t_end]
        ff = [p for p in fps if t_end - 30.0 <= p[0] < t_end]
        rows = search.rule_c(a, dd, ff)
        if any(r["class"] == "single_band" for r in rows):
            return True, len(dets)
    return False, len(dets)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-n", type=int, default=100, help="injections per cell")
    ap.add_argument("-o", "--outdir", default="results")
    args = ap.parse_args(argv)
    alerts = alertdata.load_compact(Path(args.input) / f"{args.shard}.jsonl.gz")
    rng = np.random.default_rng(SEED)
    allh = hosts(alerts)
    hs = [h for h in allh if len(h[1]) == 2]                       # rule C: both bands quiet
    hb = [(a, b) for a, bands in allh for b, arr in bands.items() if len(arr) >= search.B_MIN_PTS]   # rule B
    allh_map = {a["objectId"]: bands for a, bands in allh}
    if not hs or not hb:
        print(f"not enough quiet hosts: {len(hs)} with g and r, {len(hb)} band(s) with >= {search.B_MIN_PTS} points")
        return 1
    res = {"shard": args.shard, "seed": SEED, "n_hosts_C": len(hs), "n_host_bands_B": len(hb), "per_cell": args.n,
           "C": {}, "B": {}, "A": {}}
    for mag in C_MAGS:
        flux = float(search.mag_to_ujy(mag))
        for dur in C_DURS:
            rec = got_det = 0
            for _ in range(args.n):
                a, bands = hs[int(rng.integers(len(hs)))]
                band = int(rng.integers(1, 3))
                t = bands[band][:, 0]
                t0 = float(rng.uniform(t.min() - dur, t.max()))
                ok, nd = inject_c(a, bands, band, flux, t0, dur)
                rec += ok
                got_det += nd >= search.C_MIN_DET
            res["C"][f"m{mag}_d{dur:g}"] = {"recovered": rec / args.n, "has_3_detections": got_det / args.n}
    for mag in B_MAGS:
        flux = float(search.mag_to_ujy(mag))
        for p in B_PERIODS:
            for q in B_DUTIES:
                rec = 0
                for _ in range(args.n):
                    a, band = hb[int(rng.integers(len(hb)))]
                    t, f, s = allh_map[a["objectId"]][band].T
                    ph = ((t / p) + rng.uniform()) % 1.0
                    r = search.b_test(t, f + flux * (ph < q), s)
                    rec += bool(r and r["class"] == "periodic_tophat" and abs(r["period"] / p - 1) < 0.02)
                res["B"][f"m{mag}_P{p:g}_q{q:g}"] = rec / args.n
    maps = search.quadrant_maps([search.slim(a) for a in alerts])
    lims = np.array([m[5] for m in maps.values() if np.isfinite(m[5])])
    for m in A_MAGS:
        res["A"][f"m{m}"] = float(np.mean(lims >= m)) if len(lims) else None
    res["A"]["n_quadrants"] = int(len(lims))
    res["A"]["median_diffmaglim"] = float(np.median(lims)) if len(lims) else None
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"completeness_{args.shard}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    lines = [f"# Completeness on {args.shard} ({len(hs)} quiet g+r hosts for rule C, {len(hb)} quiet host bands with "
             f">= {search.B_MIN_PTS} points for rule B; {args.n} injections per cell, seed {SEED})", "",
             "## Rule C: single-band flash recovered as single_band", "",
             "| AB mag | " + " | ".join(f"{d:g} d" for d in C_DURS) + " |", "|---|" + "---|" * len(C_DURS)]
    for mag in C_MAGS:
        lines.append(f"| {mag} | " + " | ".join(f"{100 * res['C'][f'm{mag}_d{d:g}']['recovered']:.0f}%"
                                               for d in C_DURS) + " |")
    lines += ["", "## Rule B: periodic top-hat recovered as periodic_tophat (period within 2%)", "",
              "| AB mag, period | " + " | ".join(f"duty {q:g}" for q in B_DUTIES) + " |",
              "|---|" + "---|" * len(B_DUTIES)]
    for mag in B_MAGS:
        for p in B_PERIODS:
            lines.append(f"| {mag}, {p:g} d | " + " | ".join(f"{100 * res['B'][f'm{mag}_P{p:g}_q{q:g}']:.0f}%"
                                                           for q in B_DUTIES) + " |")
    lines += ["", "## Rule A: fraction of mapped quadrants whose 5-sigma limit reaches magnitude m", "",
              "| m | " + " | ".join(str(m) for m in A_MAGS) + " |", "|---|" + "---|" * len(A_MAGS),
              "| fraction | " + " | ".join(f"{100 * res['A'][f'm{m}']:.0f}%" if res['A'][f'm{m}'] is not None
                                          else "-" for m in A_MAGS) + " |", ""]
    (out / f"completeness_{args.shard}.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
