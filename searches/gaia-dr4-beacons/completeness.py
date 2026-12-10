"""Injection-recovery for the Gaia DR4 beacon search: flashes and pulse trains added to real per-CCD light curves.

For each cell of the grid (flux amplitude A as a fraction of the star's transit flux x length 1, 2 or 3 AF CCDs
(about 5, 10, 15 s) x mode), a fixed random half of the scored output sources (short-timescale and control) gets
an injection; the whole shard is then re-scored with the unchanged pipeline (search.score_shard), so the noise
model, the flags and the common-epoch test act on the injected events exactly as on real ones.

Modes:
  single  one flash in one random usable transit; recovered as a single-flash candidate if z_flash >= Z_SINGLE at
          the injected transit, and "detected" if a clean flash >= Z_REPEAT is found there
  repeat  flashes in two different random transits; recovered if z_flash2 >= Z_REPEAT
  pulse   a strictly periodic pulse train (duration L x 4.86 s) at the star's catalogue frequency (controls: the
          fixed pseudo-frequency); every usable CCD sample inside a pulse gets +A; recovered if z_fold >= ZF_CUT or
          z_flash2 >= Z_REPEAT

Usage: python completeness.py --shard cc-0102-001-003 --input cache -o results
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
import search   # noqa: E402

AMPS = (0.02, 0.05, 0.1, 0.2, 0.5, 1.0)
LENS = (1, 2, 3)
MODES = ("single", "repeat", "pulse")
SEED = 20261209
CCD_S = 4.86          # seconds between AF CCDs
AF_SPAN_S = 9 * 4.42  # seconds of AF exposure per transit (9 CCDs x 4.42 s TDI crossing)


def prepare(lc: dict, vst: list[dict]):
    """Baseline run: sorted inputs, which output sources are scored, their rows and usable masks."""
    order = np.lexsort((lc["sm_obs_time"], lc["source_id"]))
    lc = {k: v[order] for k, v in lc.items()}
    rows = search.score_shard(lc, vst)
    scored = {r["source_id"]: r for r in rows if r["z_flash"] is not None}
    ok = search.usable_ccds(lc)
    return lc, rows, scored, ok


def inject(lc, ok, targets, mode, A, L, rng, freqs):
    """Return a copy of af_flux with injections and {source_id: injected transit times}."""
    af = lc["af_flux"].copy()
    sid = lc["source_id"]
    starts = np.searchsorted(sid, targets)
    ends = np.searchsorted(sid, targets, side="right")
    fov = 1 + ((lc["transit_id"].astype(np.int64) >> 15) & 3)
    info = {}
    with np.errstate(all="ignore"):
        med = np.nanmedian(np.where(ok, af, np.nan), axis=1)
    for s, a, b in zip(targets, starts, ends):
        good = np.nonzero(ok[a:b].sum(1) >= search.N_CCD_MIN)[0] + a
        if mode in ("single", "repeat"):
            n = 1 if mode == "single" else 2
            if len(good) < n:
                continue
            rows_ = rng.choice(good, n, replace=False)
            t_inj = []
            for j in rows_:
                k0 = int(rng.integers(0, search.N_AF - L + 1))
                af[j, k0:k0 + L] += A * med[j]
                t_inj.append(lc["sm_obs_time"][j] + search.AF_OFFSET_S[int(fov[j])][k0] / 86400.0)
            info[int(s)] = t_inj
        else:
            f = freqs.get(int(s))
            if not f:
                continue
            t = lc["sm_obs_time"][a:b, None] + np.where((fov[a:b] == 2)[:, None], search.AF_OFFSET_S[2],
                                                         search.AF_OFFSET_S[1]) / 86400.0
            ph0 = rng.random()
            dur = L * CCD_S / 86400.0 * f                 # pulse duration in phase units
            hit = (np.mod(t * f - ph0, 1.0) < dur) & ok[a:b]
            af[a:b][hit] += A * med[a:b][:, None].repeat(search.N_AF, 1)[hit]
            info[int(s)] = int(hit.sum())
    return af, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-o", "--out", default="results")
    ap.add_argument("--amps", default=",".join(map(str, AMPS)))
    ap.add_argument("--modes", default=",".join(MODES))
    a = ap.parse_args(argv)
    lc0, vst, _meta = search.load_inputs(Path(a.input), a.shard)
    lc, rows0, scored, ok = prepare(lc0, vst)
    del lc0
    ids = np.array(sorted(scored), dtype=np.int64)
    roles = {s: ("sample" if search.in_sample(scored[s]) else scored[s]["role"]) for s in ids.tolist()}
    freqs = {}
    for s in ids.tolist():
        r = scored[s]
        freqs[s] = r["frequency"] if r["role"] == "vst" else 1.0 + 70.0 * (((s * 2654435761) % 1000003) / 1000003.0)
    rng = np.random.default_rng(SEED)
    cells = []
    t_start = time.time()
    for mode in a.modes.split(","):
        for A in map(float, a.amps.split(",")):
            for L in LENS:
                targets = np.sort(rng.choice(ids, len(ids) // 2, replace=False))
                af, info = inject(lc, ok, targets, mode, A, L, rng, freqs)
                rows = search.score_shard({**lc, "af_flux": af}, vst)
                by = {r["source_id"]: r for r in rows}
                rec = {"sample": [0, 0], "control": [0, 0], "vst": [0, 0]}
                det = {"sample": [0, 0], "control": [0, 0], "vst": [0, 0]}
                for s, t_inj in info.items():
                    r, r0 = by[s], scored[s]
                    grp = roles[s]
                    if mode == "single":
                        near = r["flash_time"] is not None and abs(float(r["flash_time"]) - t_inj[0]) < 1e-4
                        ok_rec = near and r["z_flash"] >= search.Z_SINGLE
                        ok_det = near and r["z_flash"] >= search.Z_REPEAT
                    elif mode == "repeat":
                        ok_rec = r["z_flash2"] >= search.Z_REPEAT and r0["z_flash2"] < search.Z_REPEAT
                        ok_det = ok_rec
                    else:
                        if t_inj == 0:
                            continue
                        ok_rec = ((r["z_fold"] or 0) >= search.ZF_CUT and (r0["z_fold"] or 0) < search.ZF_CUT) or \
                                 (r["z_flash2"] >= search.Z_REPEAT and r0["z_flash2"] < search.Z_REPEAT)
                        ok_det = ok_rec
                    rec[grp][0] += int(bool(ok_rec))
                    rec[grp][1] += 1
                    det[grp][0] += int(bool(ok_det))
                    det[grp][1] += 1
                cell = {"mode": mode, "amp": A, "len_ccd": L, "duration_s": round(L * CCD_S, 1),
                        "recovered": rec, "detected": det}
                cells.append(cell)
                tot = [sum(v[0] for v in rec.values()), sum(v[1] for v in rec.values())]
                print(f"{mode:6s} A={A:<5} L={L}: recovered {tot[0]}/{tot[1]} "
                      f"(sample {rec['sample'][0]}/{rec['sample'][1]}), {time.time() - t_start:.0f} s", flush=True)
    # exposure: AF seconds per scored sample source (usable transits x AF span)
    n_tr = {s: scored[s]["n_transits"] for s in ids.tolist()}
    exp_sample_h = sum(int(n_tr[s]) for s in n_tr if roles[s] == "sample") * AF_SPAN_S / 3600.0
    n_sample = sum(1 for s in n_tr if roles[s] == "sample")
    out = {"shard": a.shard, "seed": SEED, "n_scored": int(len(ids)), "n_sample": int(n_sample),
           "sample_exposure_hours": round(exp_sample_h, 2), "thresholds": {
               "Z_SINGLE": search.Z_SINGLE, "Z_REPEAT": search.Z_REPEAT, "ZF_CUT": search.ZF_CUT},
           "cells": cells}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    Path(a.out, f"completeness_{a.shard}.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    Path(a.out, f"completeness_{a.shard}.md").write_text(report(out), encoding="utf-8")
    print(f"wrote {a.out}/completeness_{a.shard}.json and .md")
    return 0


def frac(x):
    return x[0] / x[1] if x[1] else float("nan")


def report(o: dict) -> str:
    """Markdown tables: recovery by amplitude and duration for each mode (all scored sources), and the single-flash
    rate limit per star per hour of exposure if nothing is found."""
    lines = [f"# Completeness on {o['shard']} (seed {o['seed']})", "",
             f"Scored output sources: {o['n_scored']} (sample {o['n_sample']}); sample exposure "
             f"{o['sample_exposure_hours']} h of AF time. Thresholds {o['thresholds']}.", ""]
    for mode, key, title in (("single", "recovered", "single flash recovered as a candidate (z_flash >= Z_SINGLE)"),
                             ("single", "detected", "single flash detected as a clean flash >= Z_REPEAT"),
                             ("repeat", "recovered", "two flashes recovered as a repeating-flash candidate"),
                             ("pulse", "recovered", "periodic pulse train recovered (pulse or repeat)")):
        cs = [c for c in o["cells"] if c["mode"] == mode]
        if not cs:
            continue
        amps = sorted({c["amp"] for c in cs})
        lines += [f"## {title}", "", "| amplitude | " + " | ".join(f"{L * CCD_S:.0f} s" for L in LENS) + " |",
                  "|---|" + "---|" * len(LENS)]
        for A in amps:
            vals = []
            for L in LENS:
                c = next(c for c in cs if c["amp"] == A and c["len_ccd"] == L)
                tot = [sum(v[0] for v in c[key].values()), sum(v[1] for v in c[key].values())]
                vals.append(f"{100 * frac(tot):.1f}%")
            lines.append(f"| {A:g} | " + " | ".join(vals) + " |")
        lines.append("")
    cs = [c for c in o["cells"] if c["mode"] == "single"]
    if cs:
        lines += ["## Single-flash rate limit on this shard if no candidate stays unexplained (95%)", "",
                  "R < 3 / (sample exposure x completeness), flashes per star per hour of the star's light.", "",
                  "| amplitude | " + " | ".join(f"{L * CCD_S:.0f} s" for L in LENS) + " |", "|---|" + "---|" * len(LENS)]
        for A in sorted({c["amp"] for c in cs}):
            vals = []
            for L in LENS:
                c = next(c for c in cs if c["amp"] == A and c["len_ccd"] == L)
                f = frac(c["recovered"]["sample"]) if c["recovered"]["sample"][1] else frac(
                    [sum(v[0] for v in c["recovered"].values()), sum(v[1] for v in c["recovered"].values())])
                vals.append(f"{3 / (o['sample_exposure_hours'] * f):.2g}" if f and f > 0 else "none")
            lines.append(f"| {A:g} | " + " | ".join(vals) + " |")
        lines.append("")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
