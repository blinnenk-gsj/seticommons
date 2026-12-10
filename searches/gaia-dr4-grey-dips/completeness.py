"""Injection-recovery for the grey-dip search, on real light curves of one shard.

Box-shaped dips of a given G depth and duration are put into the real light curves of stars that the search
accepts as clean (scored, not a known variable, no dip above Z_CUT). The dip starts at a uniformly random time
between (first transit - duration) and the last transit, so it falls anywhere in the star's 66-month window and
the result includes Gaia's sparse time sampling. Every transit inside the dip has its G, BP and RP fluxes
multiplied by (1 - depth in that band). Three colour laws:

* grey:        the same depth in all three bands (the hypothesis);
* ism:         interstellar-like dust, A_lambda proportional to lambda^-1.2 (close to the Gaia R_V = 3.1 band
               ratios A_BP/A_G = 1.23, A_RP/A_G = 0.74);
* large_grain: flatter dust, A_lambda proportional to lambda^-0.4 (an illustrative large-grain law);
evaluated at the Gaia pivot wavelengths G 621.79 nm, BP 511.09 nm, RP 776.91 nm.

The star is re-analysed with the full pipeline (noise model, dip test, greyness, fold, common-epoch test against
the shard's other stars). A grey injection is recovered when the star becomes a candidate with its best dip
overlapping the injected one. For dust injections the script reports how often they would be (wrongly) called
grey candidates and how often they are classed red.

    python completeness.py --shard ep-0102-001-003 --input cache -n 300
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

DEPTHS = [0.01, 0.02, 0.03, 0.05, 0.1, 0.2, 0.5]
DURATIONS = [1 / 24, 0.25, 1.0, 3.0, 10.0, 30.0]          # days
COLOURS = {"grey": 0.0, "ism": 1.2, "large_grain": 0.4}   # power-law index of A_lambda
PIVOT = {"g": 621.79, "bp": 511.09, "rp": 776.91}         # nm
SEED = 20261207
R_SUN = 6.957e8                                            # m
G_BINS = [(10, 12), (12, 13), (13, 14), (14, 15), (15, 16)]


def band_depths(depth_g: float, beta: float) -> dict:
    if beta == 0:
        return {b: depth_g for b in PIVOT}
    a_g = -2.5 * math.log10(1 - depth_g)
    return {b: 1 - 10 ** (-0.4 * a_g * (PIVOT["g"] / PIVOT[b]) ** beta) for b in PIVOT}


def run(lc, sample, n: int = 300, seed: int = SEED, depths=DEPTHS, durations=DURATIONS, colours=COLOURS):
    rows, ctx, curves = search.score_shard(lc, sample, return_context=True)
    stars = {int(s["source_id"]): s for s in sample}
    hosts = [r["source_id"] for r in rows
             if not r["known_var"] and (r["z_dip"] is None or r["z_dip"] < search.Z_CUT)]
    n_clean = sum(1 for r in rows if not r["known_var"])
    hosts.sort()
    grid = []
    for cname, beta in colours.items():
        for dur in durations:
            for dep in depths:
                rng = np.random.default_rng(seed)          # common random numbers across cells
                bd = band_depths(dep, beta)
                k = cov = det = grey = red = 0
                per_g = {f"{a}-{b}": [0, 0] for a, b in G_BINS}
                for _ in range(n):
                    sid = hosts[int(rng.integers(len(hosts)))]
                    t, bands = curves[sid]
                    t0 = float(rng.uniform(t[0] - dur, t[-1]))
                    inside = (t >= t0) & (t <= t0 + dur)
                    nb = {b: (f * np.where(inside, 1 - bd[b], 1.0), e) for b, (f, e) in bands.items()}
                    r = search.analyse_star(t, nb, search.star_mags(stars[sid]), with_fold=True)
                    hit = r["z_dip"] is not None and r["z_dip"] >= search.Z_CUT and bool(
                        np.any(np.isin(r["run_times"], t[inside])))
                    ctx.judge(r, sid)
                    cand = hit and search.is_candidate(r, False)
                    cov += int(inside.sum() >= 2)
                    det += int(hit)
                    k += int(cand)
                    red += int(hit and r["colour_class"] == "red")
                    g = search.star_mags(stars[sid])["g"]
                    for a, b in G_BINS:
                        if a <= g < b or (b == G_BINS[-1][1] and g == b):
                            per_g[f"{a}-{b}"][0] += int(cand)
                            per_g[f"{a}-{b}"][1] += 1
                lo, hi = inject.wilson(k, n)
                grid.append({"colour": cname, "duration_d": dur, "depth": dep, "n": n, "covered_2plus": cov,
                             "dip_found": det, "grey_candidate": k, "fraction": k / n, "lo95": lo, "hi95": hi,
                             "classed_red": red, "by_g": per_g})
    windows = [float(curves[s][0][-1] - curves[s][0][0]) for s in hosts]
    meta = {"stars_scored": len(rows), "clean_stars": n_clean, "hosts": len(hosts),
            "mean_baseline_d": float(np.mean(windows)), "seed": seed, "z_cut": search.Z_CUT}
    return grid, meta


def limits(grid, meta, n_stars: float, label: str) -> list[dict]:
    """95% upper limits if no candidate survives: fraction of stars with >= 1 such dip in the DR4 window, and the
    rate per star per year."""
    out = []
    for c in grid:
        if c["colour"] != "grey":
            continue
        eff = n_stars * c["fraction"]
        win_yr = (meta["mean_baseline_d"] + c["duration_d"]) / 365.25
        out.append({"sample": label, "depth": c["depth"], "duration_d": c["duration_d"], "completeness": c["fraction"],
                    "n_eff": eff, "fraction_upper95": (3.0 / eff) if eff > 0 else None,
                    "rate_per_star_yr_upper95": (3.0 / (eff * win_yr)) if eff > 0 else None,
                    "min_occulter_area_m2_sun": c["depth"] * math.pi * R_SUN ** 2})
    return out


def dur_label(d: float) -> str:
    return f"{d * 24:.0f} h" if d < 1 else f"{d:g} d"


def table(grid, colour: str, field: str = "fraction") -> str:
    durs = sorted({c["duration_d"] for c in grid})
    deps = sorted({c["depth"] for c in grid})
    lines = ["| depth \\ duration | " + " | ".join(dur_label(d) for d in durs) + " |",
             "|---|" + "---|" * len(durs)]
    for dp in deps:
        cells = []
        for du in durs:
            c = next(x for x in grid if x["colour"] == colour and x["depth"] == dp and x["duration_d"] == du)
            cells.append(f"{c[field]:.3f}" if field == "fraction" else f"{c[field] / c['n']:.3f}")
        lines.append(f"| {dp:.0%} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def g_table(grid) -> str:
    lines = ["| G | " + " | ".join(f"{d:.0%}" for d in sorted({c['depth'] for c in grid})) + " |",
             "|---|" + "---|" * len({c['depth'] for c in grid})]
    for a, b in G_BINS:
        cells = []
        for dp in sorted({c["depth"] for c in grid}):
            k = sum(c["by_g"][f"{a}-{b}"][0] for c in grid if c["colour"] == "grey" and c["depth"] == dp)
            m = sum(c["by_g"][f"{a}-{b}"][1] for c in grid if c["colour"] == "grey" and c["depth"] == dp)
            cells.append(f"{k / m:.3f} ({m})" if m else "-")
        lines.append(f"| {a}-{b} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def sentence(grid, meta, lim_test, lim_full, n_full) -> str:
    def c(dp, du):
        return next(x for x in grid if x["colour"] == "grey" and x["depth"] == dp and x["duration_d"] == du)
    def lim(L, dp, du):
        return next(x for x in L if x["depth"] == dp and x["duration_d"] == du)
    tot = sum(x["n"] for x in grid)
    ism = [x for x in grid if x["colour"] == "ism" and x["depth"] >= 0.05]
    ism_grey = sum(x["grey_candidate"] for x in ism) / max(1, sum(x["n"] for x in ism))
    lg_max = max(x["fraction"] for x in grid if x["colour"] == "large_grain")
    return (f"Injection-recovery on the test shard ({meta['hosts']} clean host stars, real transit times and real "
            f"noise): {tot} box dips (depth 1-50% x duration 1 h-30 d x grey / ISM-dust / large-grain colour, "
            f"{grid[0]['n']} per cell, start uniform over the 66-month window, fixed seed), recovered when the star "
            f"becomes a grey aperiodic candidate (Z >= {search.Z_CUT:g}). Grey completeness: "
            f"{c(0.1, 1.0)['fraction']:.1%} at 10% depth for 1 d, {c(0.1, 10.0)['fraction']:.1%} for 10 d, "
            f"{c(0.5, 30.0)['fraction']:.1%} at 50% for 30 d; "
            f"{c(0.02, 10.0)['fraction']:.1%} at 2% for 10 d. Losses are mostly time sampling (a dip must cover two "
            f"good transits) and the greyness power cut at G > 14. ISM-dust dips of depth >= 5% are called grey "
            f"{ism_grey:.2%} of the time; large-grain dust (lambda^-0.4) is called grey up to {lg_max:.1%} of the time per cell.")[:1500]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True, help="folder saved by search.py --save-input")
    ap.add_argument("-n", type=int, default=300, help="injections per (colour, duration, depth) cell")
    ap.add_argument("--n-full", type=float, default=None,
                    help="scored clean stars in the full search (default: scale the test shard by rows)")
    ap.add_argument("-o", "--output", default="results")
    a = ap.parse_args(argv)
    t0 = time.time()
    lc, sample = search.load_inputs(Path(a.input), a.shard)
    grid, meta = run(lc, sample, a.n)
    # full-search scale: the DR4 epoch photometry has 121.8e9 transit rows (ESA); the test file has 3750038
    n_full = a.n_full or meta["clean_stars"] * 121.8e9 / 3750038
    lt = limits(grid, meta, meta["clean_stars"], "test shard")
    lf = limits(grid, meta, n_full, "full search (projected)")
    meta.update(n_full_projected=n_full, runtime_s=round(time.time() - t0, 1), shard=a.shard,
                injections=sum(x["n"] for x in grid))
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"completeness_{a.shard}.json").write_text(
        json.dumps({"meta": meta, "grid": grid, "limits_test": lt, "limits_full": lf}, indent=1) + "\n",
        encoding="utf-8")
    md = [f"# Completeness on {a.shard}", "", "```", json.dumps(meta, indent=1), "```", "",
          "## Grey dips: fraction recovered as grey aperiodic candidates", "", table(grid, "grey"), "",
          "## Grey dips: fraction with at least two good transits inside the dip (time sampling only)", "",
          table(grid, "grey", "covered_2plus"), "",
          "## Grey dips by G magnitude (all durations pooled; injections in brackets)", "", g_table(grid), "",
          "## ISM-like dust dips (lambda^-1.2): fraction wrongly called grey candidates", "", table(grid, "ism"), "",
          "## ISM-like dust dips: fraction classed red", "", table(grid, "ism", "classed_red"), "",
          "## Large-grain dust dips (lambda^-0.4): fraction called grey candidates", "", table(grid, "large_grain"), "",
          "## 95% upper limits if no candidate survives (full search, projected)", "",
          "| depth | duration | completeness | N_eff | fraction of stars < | rate per star per yr < | min occulter area, Sun-like star (m^2) |",
          "|---|---|---|---|---|---|---|"]
    for L in lf:
        if L["fraction_upper95"] is None:
            continue
        md.append(f"| {L['depth']:.0%} | {dur_label(L['duration_d'])} | {L['completeness']:.3f} | {L['n_eff']:.3g} | "
                  f"{L['fraction_upper95']:.2g} | {L['rate_per_star_yr_upper95']:.2g} | {L['min_occulter_area_m2_sun']:.2g} |")
    s = sentence(grid, meta, lt, lf, n_full)
    md += ["", "## Sentence", "", s, ""]
    (out / f"completeness_{a.shard}.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
