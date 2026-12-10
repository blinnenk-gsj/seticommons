"""Injection-recovery for the negative-DM pulse search, in real BL data.

Dispersed boxcar pulses (flat spectrum, the cold-plasma sweep t = t_c + K DM (f^-2 - f_c^-2) with DM of either
sign) are added to the decoded, 4-sample-summed segment of a real scan, then the full pre-registered detection
(search.process) runs on it. An injection is recovered when a cluster within w + 2 samples of the injected
band-centre time has the injected class (negative for DM < 0, excess for DM > DM_max) and is a candidate.

Amplitude: a per-channel boxcar of height a sigma_c (sigma_c = the channel's robust sd in the segment) over w
samples gives an ideal S/N of a sqrt(N_good w); the grid is set in that ideal S/N. Fluence in Jy ms uses the
radiometer equation with a nominal system equivalent flux density (SEFD; the BL 0001 data are not flux
calibrated): F = S/N SEFD sqrt(w / (2 B_eff)), B_eff = unmasked bandwidth.

    python completeness.py --shard bl57457_48006_0003-1 --input dev_cache -o results
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bldata   # noqa: E402
import dedisperse as D   # noqa: E402
import search   # noqa: E402

SEED = 20261209
DMS = (-300.0, -30.0, -5.0, 100.0)
WIDTHS = (1, 4, 16, 64)
SNRS = (6.0, 8.0, 10.0, 14.0, 20.0)
PER_RUN = 12
SEFD_JY = {"L": 10.0, "S": 12.0}   # nominal GBT values (Tsys about 20 K, gain about 2 K/Jy)


def inject(X: np.ndarray, sig_c: np.ndarray, bd: dict, dt: float, pulses: list[dict]) -> np.ndarray:
    Y = X.astype(np.float32)
    good = np.nonzero(sig_c > 0)[0]
    for p in pulses:
        a = p["snr"] / math.sqrt(len(good) * p["w"])
        delays = np.rint(D.K_DM * p["dm"] * (1 / bd["freqs"] ** 2 - 1 / bd["f_c"] ** 2) / dt).astype(np.int64)
        start = p["t"] - p["w"] // 2
        for c in good:
            t0 = start + delays[c]
            if 0 <= t0 and t0 + p["w"] <= Y.shape[0]:
                Y[t0:t0 + p["w"], c] += a * sig_c[c]
    # kept as float: rounding to integers would delete per-sample amplitudes below half a count (wide, faint pulses);
    # in the real data the 8-bit quantisation acts before the 4-sample sum, dithered by the noise
    return Y


def cells():
    return list(itertools.product(DMS, WIDTHS, SNRS))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--reps", type=int, default=3, help="injections per (DM, width, S/N) cell")
    ap.add_argument("-o", "--out", default="results")
    a = ap.parse_args(argv)
    scan, _ = search.scan_row(a.shard)
    seg = bldata.load_segment(a.input, a.shard)
    meta = seg["meta"]
    X = bldata.decode(meta, seg["blob"], search.DS)
    bd = search.band_of_meta(meta)
    dt = float(meta["attrs"]["tsamp"]) * search.DS
    sub = X[::16].astype(np.float32)
    med = np.median(sub, axis=0)
    sig_c = 1.4826 * np.median(np.abs(sub - med), axis=0)
    sg = meta["segment"]
    o0 = -(-(sg["own0"] - sg["load0"]) // search.DS)
    o1 = min(X.shape[0], -(-(sg["own1"] - sg["load0"]) // search.DS))
    slots = np.linspace(o0 + 400, o1 - 400, PER_RUN).astype(int)
    rng = np.random.default_rng(SEED)
    todo = [c for c in cells() for _ in range(a.reps)]
    order = rng.permutation(len(todo))
    todo = [todo[i] for i in order]
    results, t_start = [], time.time()
    for r0 in range(0, len(todo), PER_RUN):
        batch = todo[r0:r0 + PER_RUN]
        pulses = [{"dm": dm, "w": w, "snr": s, "t": int(slots[i] + rng.integers(-50, 51))}
                  for i, (dm, w, s) in enumerate(batch)]
        rows, info = search.process(seg, scan, X=inject(X, sig_c, bd, dt, pulses))
        for p in pulses:
            want = "negative" if p["dm"] < 0 else "excess"
            near = [r for r in rows if abs(r["t_idx"] - (sg["load0"] // search.DS + p["t"])) <= p["w"] + 2]
            best = max(near, key=lambda r: r["snr"], default=None)
            results.append({**p, "detected": best is not None, "snr_found": best["snr"] if best else None,
                            "dm_found": best["dm"] if best else None, "cls_found": best["cls"] if best else None,
                            "recovered": bool(best and best["cls"] == want and best["candidate"])})
        print(f"run {r0 // PER_RUN + 1}/{-(-len(todo) // PER_RUN)}: "
              f"{sum(x['recovered'] for x in results)}/{len(results)} recovered, {time.time() - t_start:.0f} s",
              flush=True)
    b_eff = (bd["f_max"] - bd["f_min"]) * 1e6 * (1 - info["masked_frac"])
    sefd = SEFD_JY[scan["band"]]
    table = []
    for dm, w, s in cells():
        sel = [x for x in results if x["dm"] == dm and x["w"] == w and x["snr"] == s]
        wt = w * dt
        table.append({"dm": dm, "width_ms": round(wt * 1e3, 3), "snr_injected": s, "n": len(sel),
                      "recovered": sum(x["recovered"] for x in sel), "detected": sum(x["detected"] for x in sel),
                      "fluence_jy_ms": round(s * sefd * math.sqrt(wt / (2 * b_eff)) * 1e3, 4)})
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    js = {"shard": a.shard, "seed": SEED, "per_run": PER_RUN, "reps": a.reps, "sefd_jy": sefd,
          "b_eff_hz": b_eff, "dt_s": dt, "table": table, "injections": results}
    (out / f"completeness_{a.shard}.json").write_text(json.dumps(js, indent=1) + "\n", encoding="utf-8")
    lines = [f"# Injection-recovery, shard {a.shard} ({scan['target']}, {scan['band']} band)", "",
             f"{len(results)} injections, {a.reps} per cell, {PER_RUN} per run, seed {SEED}. Recovered = candidate of "
             f"the injected class within w + 2 samples. Fluence for SEFD {sefd} Jy, B_eff {b_eff / 1e6:.0f} MHz.", "",
             "| DM | width ms | S/N inj | fluence Jy ms | recovered | detected (any cluster) |", "|---|---|---|---|---|---|"]
    for t in table:
        lines.append(f"| {t['dm']:g} | {t['width_ms']:.2f} | {t['snr_injected']:g} | {t['fluence_jy_ms']:.3f} | "
                     f"{t['recovered']}/{t['n']} | {t['detected']}/{t['n']} |")
    (out / f"completeness_{a.shard}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
