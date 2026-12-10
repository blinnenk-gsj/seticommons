"""Injection-recovery for the planet-frame laser search: what line strength the co-add of one shard would have found.

Unresolved emission lines (Gaussian, the instrument's resolution) are added to the real, continuum-normalised
spectra of a shard, moving with the companion. The "true" orbit of each injection run is one Monte Carlo draw from
the Gaia orbit's uncertainties (and a random sign when the sign is not known), so the loss from the orbit's
uncertainty is included. The whole pipeline then runs again (templates, residuals, co-add) with the shard's real
threshold, and a line counts as recovered if the pipeline classes a peak within +-2 line widths of it as a
candidate in the injected sign's frame.

    python completeness.py --shard KEY --input cache/spectra -o results [--runs 2] [--lines 40]

Writes results/completeness_<shard>.json: recovery fraction against line amplitude (relative to the continuum),
the 50% and 90% amplitudes, and the same as equivalent width (mA) and isotropic line power (W) at the median
wavelength.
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
import orbit   # noqa: E402
import search   # noqa: E402
from search import shard_spec   # noqa: E402

AMPS = [0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0]    # line amplitude, fraction of the stellar continuum
SEED = 20261209
EDGE_A = 25.0          # no injection within 25 A of the band edges
MIN_SEP_A = 30.0       # injected lines at least 30 A apart


def injection_lines(rng, band, n):
    lo, hi = band[0] + EDGE_A, band[1] - EDGE_A
    out = []
    while len(out) < n:
        x = float(rng.uniform(lo, hi))
        if all(abs(x - y) >= MIN_SEP_A for y in out):
            out.append(x)
    return sorted(out)


def run(key: str, folder: Path, runs: int, n_lines: int, threshold: float | None, shards_file: str) -> dict:
    spec = shard_spec(key, shards_file)
    spectra, _ = search.load_spectra(spec, folder, None)
    usable = search.select_usable(spec, spectra)
    ins = spec["instrument"]
    t = orbit.bjd_to_tdays([s["bjd"] for s in usable])
    if threshold is None:
        base = search.analyse(usable, spec, seed=orbit.seed_of(key))
        threshold = base["threshold"]
    else:
        base = search.analyse(usable, spec, threshold=threshold)
    tested = list(base["signs"])     # the sign(s) the pipeline tests on these spectra (both if not decided)
    d = orbit.orbit_draws(spec["orbit"], seed=orbit.seed_of(spec["source_id"]))
    vdraw = orbit.velocities(np.asarray(t)[None, :], d)["v_comp"]          # (N_MC, n): row 0 nominal
    gamma = spec.get("radial_velocity") or 0.0
    rng = np.random.default_rng(SEED)
    fwhm_px = (search.C_KMS / search.RESOLUTION[ins]) / (search.C_KMS * search.LNL_STEP)
    lngrid = search.make_grid(ins, spec.get("band"))
    sign_known = spec["orbit"]["solution_type"] == "AstroSpectroSB1"
    table = []
    for amp in AMPS:
        rec = tot = 0
        for r in range(runs):
            lams = injection_lines(rng, spec.get("band") or search.BAND[ins], n_lines)
            # every line moves with its own Monte Carlo draw of the orbit and its own tested sign
            ks = rng.integers(1, vdraw.shape[0], size=len(lams))
            sg = [1 if sign_known else int(rng.choice(tested)) for _ in lams]
            vs = [gamma + s * vdraw[k] for s, k in zip(sg, ks)]
            A = search.analyse(usable, spec, inject={"lam": lams, "amp": [amp] * len(lams), "vs": vs},
                               threshold=threshold)
            for lam, s in zip(lams, sg):
                tot += 1
                if s not in A["signs"]:    # the spectra chose the other sign: this line cannot be recovered
                    continue
                cand = [p["pixel"] for p in A["peaks"] if p["sign"] == s and p["class"] == "candidate"]
                x0 = (math.log(lam) - lngrid[0]) / search.LNL_STEP
                rec += any(abs(c - x0) <= 2 * fwhm_px for c in cand)
        table.append({"amp": amp, "recovered": rec, "injected": tot, "fraction": rec / tot if tot else None})
        print(f"{key} amp {amp}: {rec}/{tot}", flush=True)

    def amp_at(f):
        xs = [math.log10(r["amp"]) for r in table]
        ys = [r["fraction"] for r in table]
        for i in range(1, len(xs)):
            if ys[i - 1] < f <= ys[i]:
                return 10 ** (xs[i - 1] + (f - ys[i - 1]) * (xs[i] - xs[i - 1]) / (ys[i] - ys[i - 1]))
        return None if ys[-1] < f else 10 ** xs[0]
    lam_med = float(np.median(np.exp(lngrid)))
    fcont = float(search.continuum_flux(spec, np.array([lam_med]))[0])
    d_m = 1000.0 / spec["parallax"] * search.PC_M if spec.get("parallax") else float("nan")
    fwhm_nm = lam_med / 10.0 / search.RESOLUTION[ins]

    def phys(a):
        if a is None:
            return None
        return {"amp": a, "ew_ma": a * fwhm_nm * 10 * 1.0645 * 1000,
                "line_flux_w_m2": a * fcont * fwhm_nm * 1.0645,
                "isotropic_power_w": a * fcont * fwhm_nm * 1.0645 * 4 * math.pi * d_m ** 2}
    return {"shard": key, "host": spec.get("known_system") or spec["gaia_candidate_id"],
            "n_spectra": len(usable), "threshold_z": threshold, "runs_per_amp": runs, "lines_per_run": n_lines,
            "seed": SEED, "lam_median_a": lam_med, "distance_pc": 1000.0 / spec["parallax"] if spec.get("parallax") else None,
            "recovery": table, "max_fraction": max((r["fraction"] or 0.0) for r in table),
            "a25": phys(amp_at(0.25)), "a50": phys(amp_at(0.5)), "a90": phys(amp_at(0.9))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-o", "--out", default="results")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--lines", type=int, default=40)
    ap.add_argument("--threshold", type=float, help="the shard's threshold (default: out/<shard>.report.json)")
    ap.add_argument("--shards-file", default=str(HERE / "shards.json"))
    a = ap.parse_args(argv)
    thr = a.threshold
    rep = HERE / "out" / f"{a.shard}.report.json"
    if thr is None and rep.is_file():
        thr = json.loads(rep.read_text(encoding="utf-8"))["threshold_z"]
    res = run(a.shard, Path(a.input), a.runs, a.lines, thr, a.shards_file)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / f"completeness_{a.shard}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("max_fraction", "a25", "a50", "a90")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
