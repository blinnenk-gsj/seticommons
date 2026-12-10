"""Injection-recovery for the ZTF grey-dip search: recall against depth and duration.

Box-shaped dips are put into the light curves of host stars: by default the real light curves of one shard's
stars that the search scores and that have no dip above Z_CUT (read from the input cache, so the real ZTF epochs,
gaps and noise are used); with --synthetic, ZTF-like synthetic light curves (synthetic_curve). The dip starts at
a uniformly random time between (first epoch - duration) and the last epoch. Every epoch inside the dip has its
flux multiplied by (1 - depth in its band). Three colour laws:

* grey:        the same fractional depth in g and r (the hypothesis);
* ism:         R_V = 3.1 dust, A_g / A_r = search.K_DUST (1.397);
* large_grain: flatter dust, A_lambda ~ lambda^-0.4 at ZTF g 4746 A and r 6366 A (A_g / A_r = 1.125), an
               illustrative large-grain law.
The depth on the grid is the r-band depth; the g depth follows from the colour law.

The star is re-analysed with the full pipeline (noise model, dip test, greyness, fold, slow-fade cut, and the
common-exposure test against the shard's other stars). A grey injection is recovered when the star becomes a
candidate with its best dip overlapping the injected epochs. For dust injections the script reports how often
they would wrongly become grey candidates.

    python completeness.py --shard ztf000626-c12 -n 200            # real light curves from ./cache
    python completeness.py --synthetic -n 200                    # synthetic light curves
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from opensetikit import inject   # noqa: E402
import search   # noqa: E402

DEPTHS = [0.02, 0.05, 0.1, 0.2, 0.5]
DURATIONS = [1 / 24, 0.25, 1.0, 3.0, 10.0, 30.0]          # days
WAVE = {"g": 4746.0, "r": 6366.0}                           # ZTF effective wavelengths, Angstrom
COLOURS = {"grey": 1.0, "ism": search.K_DUST, "large_grain": (WAVE["r"] / WAVE["g"]) ** 0.4}   # A_g / A_r
SEED = 20261207
R_SUN = 6.957e8                                            # m


def band_depths(depth_r: float, k: float) -> tuple[float, float]:
    """(g depth, r depth) for an r depth and A_g / A_r = k."""
    return 1.0 - (1.0 - depth_r) ** k, depth_r


def synthetic_curve(rng: np.random.Generator, sigma_g: float = 0.012, sigma_r: float = 0.010,
                    years: int = 6, t0: float = 58200.0, oid_base: int = 1000) -> dict:
    """A ZTF-like light curve: observing seasons of 240 nights a year, a visit every 2 nights with 75% clear
    weather, each visit a g and an r epoch 0.5-3 h apart (sometimes a second r), two fields (objects) per band
    with independent zero points, Gaussian errors. Fluxes are relative (median 1)."""
    t, band, oid = [], [], []
    for y in range(years):
        for night in range(0, 240, 2):
            if rng.random() > 0.75:
                continue
            tn = t0 + 365.25 * y + night + rng.uniform(0.15, 0.3)
            field = int(rng.integers(2))
            t.append(tn), band.append(0), oid.append(oid_base + field)
            t.append(tn + rng.uniform(0.02, 0.125)), band.append(1), oid.append(oid_base + 10 + field)
            if rng.random() < 0.3:
                t.append(tn + rng.uniform(0.13, 0.2)), band.append(1), oid.append(oid_base + 10 + field)
    t, band, oid = np.array(t), np.array(band, dtype=np.int64), np.array(oid, dtype=np.int64)
    sig = np.where(band == 0, sigma_g, sigma_r)
    flux = 1.0 + rng.normal(0.0, 1.0, len(t)) * sig
    order = np.lexsort((oid, band, t))
    t, band, oid, flux, sig = t[order], band[order], oid[order], flux[order], sig[order]
    expid = (np.round(t * 1e4)).astype(np.int64) * 10 + band          # one exposure per epoch
    return {"t": t, "band": band, "oid": oid, "expid": expid, "flux": flux, "ferr": sig * flux}


def synthetic_shard(n_stars: int = 60, seed: int = SEED) -> tuple[dict, dict]:
    """Synthetic shard: {sid: curve} with shared exposures (all stars observed in the same exposures)."""
    rng = np.random.default_rng(seed)
    base = synthetic_curve(rng)
    curves, stars = {}, {}
    for i in range(n_stars):
        sid = 1000 + i
        sg = float(rng.uniform(0.006, 0.025))
        c = {k: v.copy() for k, v in base.items()}
        sig = np.where(c["band"] == 0, sg, 0.85 * sg)
        c["flux"] = 1.0 + rng.normal(0.0, 1.0, len(c["t"])) * sig
        c["ferr"] = sig * c["flux"]
        curves[sid] = c
        stars[sid] = {"source_id": sid, "phot_g_mean_mag": 13.0 + 3.0 * (sg - 0.006) / 0.019}
    return curves, stars


def inject_box(curve: dict, t0: float, dur: float, dg: float, dr: float) -> tuple[dict, np.ndarray]:
    inside = (curve["t"] >= t0) & (curve["t"] <= t0 + dur)
    fac = np.where(inside, np.where(curve["band"] == 0, 1.0 - dg, 1.0 - dr), 1.0)
    c = dict(curve)
    c["flux"], c["ferr"] = curve["flux"] * fac, curve["ferr"] * fac
    return c, inside


def run(curves: dict, stars: dict, n: int = 200, seed: int = SEED, depths=DEPTHS, durations=DURATIONS,
        colours=COLOURS):
    rows, ctx = search.score_curves(curves, stars, return_context=True)
    hosts = sorted(r["source_id"] for r in rows if r["z_dip"] is None or r["z_dip"] < search.Z_CUT)
    if not hosts:
        raise ValueError("no host stars")
    grid = []
    for cname, k in colours.items():
        for dur in durations:
            for dep in depths:
                rng = np.random.default_rng(seed)          # common random numbers across cells
                dg, dr = band_depths(dep, k)
                rec = cov = det = red = grey_cls = 0
                for _ in range(n):
                    sid = hosts[int(rng.integers(len(hosts)))]
                    cur = curves[sid]
                    t0 = float(rng.uniform(cur["t"][0] - dur, cur["t"][-1]))
                    c, inside = inject_box(cur, t0, dur, dg, dr)
                    r = search.analyse_star(c, with_fold=True)
                    hit = False
                    if r["z_dip"] is not None and r["z_dip"] >= search.Z_CUT:
                        a, b = r["run_idx"]
                        hit = bool(inside[a:b].any())
                    ctx.judge(r, c, sid)
                    cand = hit and search.is_candidate(r)
                    cov += int(inside.sum() >= 2)
                    det += int(hit)
                    rec += int(cand)
                    red += int(hit and r["colour_class"] == "red")
                    grey_cls += int(hit and r["colour_class"] == "grey")
                lo, hi = inject.wilson(rec, n)
                grid.append({"colour": cname, "duration_d": dur, "depth_r": dep, "depth_g": dg, "n": n,
                             "covered_2plus": cov, "dip_found": det, "classed_grey": grey_cls, "classed_red": red,
                             "candidate": rec, "fraction": rec / n, "lo95": lo, "hi95": hi})
    base = [float(curves[s]["t"][-1] - curves[s]["t"][0]) for s in hosts]
    meta = {"stars_scored": len(rows), "hosts": len(hosts), "mean_baseline_d": float(np.mean(base)), "seed": seed,
            "z_cut": search.Z_CUT}
    return grid, meta


def limits(grid, meta, n_stars: float, label: str) -> list[dict]:
    """95% upper limits if no candidate survives: fraction of stars with >= 1 such grey dip over the ZTF baseline,
    and the rate per star per year (Poisson: 3 / effective number of stars)."""
    out = []
    for c in grid:
        if c["colour"] != "grey":
            continue
        eff = n_stars * c["fraction"]
        win_yr = (meta["mean_baseline_d"] + c["duration_d"]) / 365.25
        out.append({"sample": label, "depth": c["depth_r"], "duration_d": c["duration_d"],
                    "completeness": c["fraction"], "n_eff": eff,
                    "fraction_upper95": (3.0 / eff) if eff > 0 else None,
                    "rate_per_star_yr_upper95": (3.0 / (eff * win_yr)) if eff > 0 else None,
                    "min_occulter_area_m2_sun": c["depth_r"] * math.pi * R_SUN ** 2})
    return out


def dur_label(d: float) -> str:
    return f"{d * 24:.0f} h" if d < 1 else f"{d:g} d"


def table(grid, colour: str, field: str = "fraction") -> str:
    durs = sorted({c["duration_d"] for c in grid})
    deps = sorted({c["depth_r"] for c in grid})
    lines = ["| depth \\ duration | " + " | ".join(dur_label(d) for d in durs) + " |", "|---|" + "---|" * len(durs)]
    for dp in deps:
        cells = []
        for du in durs:
            c = next(x for x in grid if x["colour"] == colour and x["depth_r"] == dp and x["duration_d"] == du)
            cells.append(f"{c[field]:.3f}" if field == "fraction" else f"{c[field] / c['n']:.3f}")
        lines.append(f"| {dp:.0%} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", help="shard whose cached inputs host the injections")
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--synthetic", action="store_true", help="use synthetic ZTF-like light curves instead")
    ap.add_argument("-n", type=int, default=200, help="injections per (colour, duration, depth) cell")
    ap.add_argument("--n-full", type=float, default=None, help="scored stars in the full search (for limits)")
    ap.add_argument("-o", "--output", default="results")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.synthetic:
        curves, stars = synthetic_shard()
        label = "synthetic"
    else:
        if not a.shard:
            ap.error("--shard is required unless --synthetic")
        curves, stars = search.load_curves(a.shard, Path(a.cache), offline=True)
        label = a.shard
    grid, meta = run(curves, stars, a.n)
    lt = limits(grid, meta, meta["stars_scored"], label)
    lf = limits(grid, meta, a.n_full, "full search (projected)") if a.n_full else []
    meta.update(runtime_s=round(time.time() - t0, 1), shard=label, injections=sum(x["n"] for x in grid),
                n_full=a.n_full)
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"completeness_{label}.json").write_text(
        json.dumps({"meta": meta, "grid": grid, "limits_shard": lt, "limits_full": lf}, indent=1) + "\n",
        encoding="utf-8")
    md = [f"# Completeness on {label}", "", "```", json.dumps(meta, indent=1), "```", "",
          "## Grey dips: fraction recovered as grey aperiodic candidates (rows: depth)", "", table(grid, "grey"), "",
          "## Grey dips: fraction with at least two epochs inside the dip (sampling only)", "",
          table(grid, "grey", "covered_2plus"), "",
          "## R_V = 3.1 dust dips (rows: r depth): fraction wrongly called grey candidates", "", table(grid, "ism"), "",
          "## R_V = 3.1 dust dips: fraction classed red", "", table(grid, "ism", "classed_red"), "",
          "## Large-grain dust dips (A_g/A_r = 1.125): fraction called grey candidates", "",
          table(grid, "large_grain"), ""]
    for L, name in ((lt, "this sample"), (lf, "full search (projected)")):
        if not L:
            continue
        md += [f"## 95% upper limits if no candidate survives ({name})", "",
               "| depth | duration | completeness | N_eff | fraction of stars < | rate per star per yr < | "
               "min occulter area, Sun-like star (m^2) |", "|---|---|---|---|---|---|---|"]
        for x in L:
            if x["fraction_upper95"] is None:
                continue
            md.append(f"| {x['depth']:.0%} | {dur_label(x['duration_d'])} | {x['completeness']:.3f} | "
                      f"{x['n_eff']:.3g} | {x['fraction_upper95']:.2g} | {x['rate_per_star_yr_upper95']:.2g} | "
                      f"{x['min_occulter_area_m2_sun']:.2g} |")
        md.append("")
    (out / f"completeness_{label}.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
