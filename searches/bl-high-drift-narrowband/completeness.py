"""Injection-recovery for the high-drift narrowband search, in the real data of one shard.

Drifting tones are added to the power arrays of the three ON scans of a saved shard (python search.py --shard KEY
--save-input cache), continuing in frequency between scans at their drift rate, and the unchanged pipeline
(search.search_arrays) is run on the injected arrays. A tone is recovered if the pipeline returns a 'candidate'
event within FREQ_TOL_CH channels of the injected frequency at the middle of ON scan 1 and within DRIFT_TOL_STEPS of its drift.

Tone model: power a x bandpass(channel) in each spectrum, shared between the two channels nearest the tone's
frequency in proportion to distance (a triangular channel response; the real polyphase response scallops
more, see README). The amplitude is set from the wanted per-scan S/N: a = snr x sigma_x / sqrt(n_spectra), with
sigma_x the median robust scatter of the normalised spectra of that scan. Tones are placed at random channels of
the part, at least 600 channels apart, in the longest stretch of the part inside the analysed band ranges and outside the RFI bands (those are
excluded by design; the README reports the searched fraction separately). Fixed seed.

    python completeness.py --shard KEY --input cache -o results
writes results/completeness_<KEY>.json and .md.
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
import bldata  # noqa: E402
import search  # noqa: E402
from opensetikit.inject import wilson  # noqa: E402

DRIFTS = (5.0, 10.0, 25.0, 50.0, 100.0, 200.0, 300.0, 370.0)    # |drift| Hz/s, both signs, if <= the part's limit
SNRS = (5.0, 7.0, 10.0, 15.0, 25.0, 50.0)                        # injected per-scan S/N
PER_TRIAL = 24
SPACING = 600


def sigma_x(power: np.ndarray) -> float:
    x = search.normalise(power, 0)
    med = np.median(x, axis=0)
    return float(np.median(1.4826 * np.median(np.abs(x - med), axis=0)))


def inject(power: np.ndarray, hdr: dict, r0: int, f_mhz: np.ndarray, drift: float, dt0: float, amp: float) -> np.ndarray:
    """Add tones that are at f_mhz at time 0 of the first ON scan; this scan starts dt0 s later."""
    p = power.astype(np.float64, copy=True)
    bp = np.median(power, axis=0).astype(np.float64)
    n = p.shape[0]
    t = dt0 + np.arange(n) * float(hdr["tsamp"])
    for f in f_mhz:
        ch = (f + drift * t / 1e6 - float(hdr["fch1"])) / float(hdr["foff"]) - r0
        lo = np.floor(ch).astype(int)
        w = ch - lo
        for i in range(n):
            for c, wt in ((lo[i], 1.0 - w[i]), (lo[i] + 1, w[i])):
                if 0 <= c < p.shape[1]:
                    p[i, c] += amp * wt * bp[c]
    return p.astype(np.float32)


def placements(scan0: search.Scan, c0: int, c1: int, band: str, rng, k: int) -> np.ndarray:
    ok = []
    for c in range(c0 + SPACING // 3, c1 - SPACING // 3):
        f = scan0.freq_mhz(c)
        if search.in_ranges(f, search.BAND_RANGES[band]) and not search.rfi_band(f):
            ok.append(c)
    ok = np.array(ok)
    rng.shuffle(ok)
    chosen = []
    for c in ok:
        if all(abs(c - d) >= SPACING for d in chosen):
            chosen.append(c)
        if len(chosen) == k:
            break
    return np.array(sorted(chosen))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-o", "--out", default="results")
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--per-trial", type=int, default=PER_TRIAL)
    a = ap.parse_args(argv)
    t0 = time.time()
    cad, part, powers, hdrs, win, _ = search.read_shard(a.shard, a.input, None, 1)
    r0, _, c0, c1 = win
    band = cad["band"]
    # work on the longest clean stretch of the part (inside the analysed ranges, outside the RFI bands), with a
    # 1024-channel margin, aligned to coarse channels: the tones go there and the de-Doppler is 3-5x cheaper
    f = float(hdrs[0]["fch1"]) + (np.arange(c0, c1)) * float(hdrs[0]["foff"])
    clean = np.array([search.in_ranges(x, search.BAND_RANGES[band]) and not search.rfi_band(x) for x in f])
    edges = np.diff(np.r_[0, clean.astype(int), 0])
    starts, stops = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
    j = int(np.argmax(stops - starts))
    run0, run1 = c0 + int(starts[j]), c0 + int(stops[j])
    a0 = max(r0, ((run0 - bldata.NFINE) // bldata.NFINE) * bldata.NFINE)
    a1 = min(r0 + powers[0].shape[1], run1 + bldata.NFINE)
    powers = [p[:, a0 - r0:a1 - r0] for p in powers]
    r0, c0, c1 = a0, max(c0, run0 - 512), min(c1, run1 + 512)
    print(f"clean stretch {run0}-{run1} ({(run1 - run0) * abs(float(hdrs[0]['foff'])):.1f} MHz), "
          f"working on channels {a0}-{a1}", flush=True)
    base_rows, kmax, scans = search.search_arrays(powers, hdrs, r0, c0, c1, band)
    base_ids = {r["id"] for r in base_rows if r["kind"] == "event" and r["cls"] == "candidate"}
    on_idx = (0, 2, 4)
    sig = {i: sigma_x(powers[i]) for i in on_idx}
    n_spec = {i: powers[i].shape[0] for i in on_idx}
    dmax = abs(scans[0].step) * kmax
    rng = np.random.default_rng(a.seed)
    cells = []
    for dabs in DRIFTS:
        if dabs > dmax:
            continue
        for sign in (1.0, -1.0):
            for s in SNRS:
                cells.append((sign * dabs, s))
    results = []
    for drift, s in cells:
        chans = placements(scans[0], run0 - r0, run1 - r0, band, rng, a.per_trial)
        f0 = np.array([scans[0].freq_mhz(int(c)) + rng.uniform(-0.5, 0.5) * float(hdrs[0]["foff"]) for c in chans])
        inj = list(powers)
        for i in on_idx:
            dt0 = (float(hdrs[i]["tstart"]) - float(hdrs[0]["tstart"])) * 86400.0
            amp = s * sig[i] / math.sqrt(n_spec[i])
            inj[i] = inject(powers[i], hdrs[i], r0, f0, drift, dt0, amp)
        # OFF scans are unchanged: reuse their de-Doppler arrays
        on_scans = [search.Scan(inj[i], hdrs[i], r0, kmax, "ON", c0 - r0, c1 - r0) for i in on_idx]
        full = [on_scans[0], scans[1], on_scans[1], scans[3], on_scans[2], scans[5]]
        rows = search.analyse(full, c0 - r0, c1 - r0, band)
        ev = [r for r in rows if r["kind"] == "event" and r["cls"] == "candidate" and r["id"] not in base_ids]
        found = 0
        tol = search.FREQ_TOL_CH * abs(float(hdrs[0]["foff"]))
        for f in f0:
            fmid = f + drift * scans[0].tspan / 2e6        # injected frequency at the middle of ON scan 1
            if any(abs(r["freq_mid_mhz"] - fmid) <= tol and abs(r["drift_hz_s"] - drift) <= search.DRIFT_TOL_STEPS *
                   abs(scans[0].step) + 1e-9 for r in ev):
                found += 1
        lo, hi = wilson(found, len(f0))
        results.append({"drift_hz_s": drift, "snr_per_scan": s, "snr_comb": s * math.sqrt(3), "n": int(len(f0)),
                        "recovered": found, "fraction": found / max(1, len(f0)), "ci95": [lo, hi]})
        print(f"drift {drift:+7.1f} Hz/s  S/N/scan {s:5.1f}: {found}/{len(f0)}", flush=True)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"shard": a.shard, "target": cad["target"], "band": band, "channels": [c0, c1], "clean_stretch": [run0, run1], "kmax": kmax,
            "drift_step_hz_s": abs(scans[0].step), "max_drift_hz_s": dmax, "sigma_x": sig, "seed": a.seed,
            "per_trial": a.per_trial, "runtime_s": round(time.time() - t0, 1), "cells": results}
    (out / f"completeness_{a.shard}.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    snrs = sorted({r["snr_per_scan"] for r in results})
    lines = [f"# Injection-recovery, shard {a.shard} ({cad['target']}, {band} band, channels {c0}-{c1})", "",
             f"{a.per_trial} tones per cell, fixed seed {a.seed}; recovered = a 'candidate' event at the injected "
             "frequency and drift. Rows: drift (Hz/s); columns: injected S/N per ON scan (combined S/N = x 1.73).", "",
             "| drift | " + " | ".join(f"{s:g}" for s in snrs) + " |", "|---|" + "---|" * len(snrs)]
    for d in sorted({r["drift_hz_s"] for r in results}):
        cells_d = {r["snr_per_scan"]: r for r in results if r["drift_hz_s"] == d}
        lines.append(f"| {d:+g} | " + " | ".join(f"{cells_d[s]['recovered']}/{cells_d[s]['n']}" if s in cells_d else ""
                                                for s in snrs) + " |")
    (out / f"completeness_{a.shard}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"done in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
