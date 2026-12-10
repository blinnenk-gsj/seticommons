"""Threshold calibration for the grey-dip search: the false-grey-dip rate on time-scrambled light curves.

Two measurements on one shard's stars that Gaia does not already classify as variable (study mode; the
calibration shards below include the catalogued variables, which can become candidates since 2026-12-07):

1. Brute force. Every star's good transits are shuffled K times: the transit times (and so the gaps between
   transits) stay where they are, and each transit keeps its G, BP and RP fluxes and errors together. Shuffling
   destroys any real dip but keeps every outlier. Each shuffled light curve goes through the full dip test and
   the greyness test (the fold test and the common-epoch test are skipped: both can only remove dips, so the
   count is conservative). The number of shuffled light curves that would be grey candidates gives a direct
   upper limit on the false-grey-dip probability per star.

2. Extrapolation. Two shuffled transits can only make a false grey dip if each of them is itself a grey outlier
   (G at least Z_EACH sigma and DEPTH_MIN low, BP and RP low by the same fraction). If such transits occur at a
   rate q per transit, a star with n transits has on average (nq)^2 ordered pairs of them, and a random order
   puts a given pair next to each other with probability about 1/n per order, so it has about n q^2 false grey
   pairs. The pair reaches Z_CUT only if (z1 + z2)/sqrt(2) >= Z_CUT, so at least one of the two has
   z >= Z_CUT/sqrt(2); with q_hi the rate of those, the expected false grey dips per star are at most
   n q q_hi. Rates come from the shard's own transits (point value and 95% upper limit).

Calibration phase (preregistration.md, "False-dip calibration"): before the full search, 200 calibration shards
(calibration_keys: shard keys sorted as strings, numbers 0, 167, ..., 33233) are each run with the shard command
below, by volunteers, as the search gaia-dr4-grey-dips-calibration. Each run scrambles every scored star of the
shard, catalogued variables included, 1000 times and writes a canonical per-star CSV (integer counts only,
out/<shard>.calibration.csv) and a shard answer (out/<shard>.calibration.answer.json) whose summary holds the
shard's counts: grey false dips at Z >= 12, 15, 20 and 30 among the trials, for all stars and for the stars that
are not catalogued variables. The maintainer then pools the settled shards (--pool) and applies the
pre-registered Z_CUT rule.

    python calibrate.py --shard ep-0102-001-003 --input cache -k 2000          # study of one shard (JSON)
    python calibrate.py --shard ep-0102-001-003 --out out                      # calibration shard: live inputs
    python calibrate.py --shard ep-0102-001-003 --input cache --out out        # the same from saved inputs
    python calibrate.py --keys shards.json                                     # the 200 calibration keys
    python calibrate.py --pool shards_of_calibration_search.json               # pooled rates and the Z_CUT rule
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
import search   # noqa: E402

TARGET = 1e-8
SEED = 20261207
CAL_SHUFFLES = 1000                 # shuffles per star on each calibration shard (pre-registered)
CAL_STEP, CAL_N = 167, 200          # calibration shards: every 167th key in string order, 200 of them
ZCUTS = (12, 15, 20, 30)            # Z_CUT stays 12 or becomes the smallest of 15, 20, 30 that meets TARGET
CAL_COLUMNS = ["source_id", "n_good", "known_var", "trials", "above_z12", "grey_z12", "grey_z15", "grey_z20",
               "grey_z30", "grey_outliers"]


def poisson_cdf(k: int, lam: float) -> float:
    """P(N <= k) for N ~ Poisson(lam), summed in log space (no underflow for large k or lam)."""
    if lam <= 0:
        return 1.0
    ll = math.log(lam)
    return min(1.0, sum(math.exp(i * ll - lam - math.lgamma(i + 1)) for i in range(int(k) + 1)))


def poisson_upper(k: int, cl: float = 0.95) -> float:
    """Upper limit on a Poisson mean after observing k events."""
    lo, hi = 0.0, 10.0 + 10 * k
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if poisson_cdf(k, mid) > 1 - cl:   # P(N <= k | mid)
            lo = mid
        else:
            hi = mid
    return hi


def grey_outliers(bands_model: dict) -> np.ndarray:
    """Transits that are single-transit grey outliers (the greyness test applied to one transit, with the power
    requirement relaxed by sqrt(2) because a two-transit dip averages two of them)."""
    dg, sg, _ = bands_model["g"]
    dbp, sbp, _ = bands_model["bp"]
    drp, srp, _ = bands_model["rp"]
    cls = search.colour_class(dg, sg, dbp, sbp, drp, srp, power=math.sqrt(2) * search.GREY_POWER)
    return (dg / sg >= search.Z_EACH) & (dg >= search.DEPTH_MIN) & (cls == "grey")


def calibrate(lc, sample, k: int, seed: int = SEED, include_variables: bool = False, per_star: list | None = None) -> dict:
    """include_variables: also scramble catalogued variables (the calibration shards do: they can be candidates).
    per_star: if a list, one row of integer counts per scrambled star is appended to it (CAL_COLUMNS)."""
    stars = {int(s["source_id"]): s for s in sample}
    curves = search.group_light_curves(lc, stars)
    rng = np.random.default_rng(seed)
    n_stars = n_trials = n_tr = 0
    classes: dict[str, int] = {}
    grey_trials = []
    m_total, pair_sum, n_sum = 0, 0.0, 0
    zs_grey = []
    for sid in sorted(curves):
        t, bands = curves[sid]
        known = search.known_variable(stars[sid])
        if len(t) < search.N_GOOD_MIN or (known and not include_variables):
            continue
        mags = search.star_mags(stars[sid])
        model = {b: search.band_model(f, e, search.add_error(b, mags[b])) for b, (f, e) in bands.items()}
        n = len(t)
        n_stars += 1
        n_tr += n
        n_sum += n
        go = grey_outliers(model)
        m = int(go.sum())
        zs_grey += list((model["g"][0] / model["g"][1])[go])
        m_total += m
        pair_sum += m * (m - 1) / n
        d, s, _ = model["g"]
        z, w = d / s, 1.0 / s ** 2
        perm = np.argsort(rng.random((k, n)), axis=1)
        zb, *_ = search.best_dip(z[perm], d[perm], w[perm], np.diff(t) <= search.GAP_MAX)
        n_trials += k
        above, grey_z = 0, []
        for j in np.nonzero(zb >= min(search.Z_CUT, ZCUTS[0]))[0]:
            pb = {b: (v[0][perm[j]], v[1][perm[j]]) for b, v in bands.items()}
            r = search.analyse_star(t, pb, mags, with_fold=False)
            above += 1
            classes[r["colour_class"]] = classes.get(r["colour_class"], 0) + 1
            if r["colour_class"] == "grey":
                grey_z.append(r["z_dip"])
                grey_trials.append({"source_id": sid, "z_dip": r["z_dip"], "depth_g": r["depth_g"]})
        if per_star is not None:
            per_star.append({"source_id": sid, "n_good": n, "known_var": int(known), "trials": k, "above_z12": above,
                             **{f"grey_z{c}": sum(1 for z in grey_z if z >= c) for c in ZCUTS},
                             "grey_outliers": m})
    q95 = poisson_upper(m_total) / max(n_tr, 1)
    mean_n = n_sum / max(n_stars, 1)
    by_zcut = {}
    for zc in (8, 10, 12, 15, 20):
        m_hi = sum(1 for z in zs_grey if z >= zc / math.sqrt(2))
        q, q_hi = m_total / max(n_tr, 1), m_hi / max(n_tr, 1)
        by_zcut[str(zc)] = {"grey_outliers_above": m_hi, "per_star": mean_n * q * q_hi,
                            "per_star_upper95": mean_n * q95 * poisson_upper(m_hi) / max(n_tr, 1)}
    return {
        "stars": n_stars, "transits": n_tr, "shuffles_per_star": k, "seed": seed, "z_cut": search.Z_CUT,
        "include_variables": include_variables,
        "brute_force": {"trials": n_trials, "dips_above_z_cut_by_class": dict(sorted(classes.items())),
                        "grey": len(grey_trials), "grey_rate": len(grey_trials) / max(n_trials, 1),
                        "grey_rate_upper95": poisson_upper(len(grey_trials)) / max(n_trials, 1),
                        "grey_by_z_cut": {str(c): sum(1 for g in grey_trials if g["z_dip"] >= c) for c in ZCUTS},
                        "grey_examples": grey_trials[:10]},
        "extrapolation": {"grey_outlier_transits": m_total, "per_transit_rate_upper95": q95,
                          "mean_transits_per_star": mean_n,
                          "expected_false_grey_pairs_per_star": pair_sum / max(n_stars, 1),
                          "upper95_per_star_from_q": mean_n * q95 * q95,
                          "grey_outlier_z": sorted(round(float(z), 1) for z in zs_grey),
                          "false_grey_dips_per_star_by_z_cut": by_zcut},
        "target_per_star": TARGET,
    }


def calibration_keys(keys) -> list[str]:
    """The 200 pre-registered calibration shards: the keys sorted as strings, numbers 0, 167, ..., 33233."""
    ks = sorted(str(k) for k in keys)
    return ks[0:CAL_STEP * CAL_N:CAL_STEP][:CAL_N]


def shard_summary(rows: list[dict], n_transits: int) -> dict:
    """The shard answer's summary: named integer counts that the maintainer pools (and that two runs of the same
    shard must reproduce exactly)."""
    out = {"stars": len(rows), "stars_known_var": sum(r["known_var"] for r in rows), "transits": n_transits,
           "trials": sum(r["trials"] for r in rows), "above_z12": sum(r["above_z12"] for r in rows),
           "grey_outlier_transits": sum(r["grey_outliers"] for r in rows)}
    out.update({f"grey_z{c}": sum(r[f"grey_z{c}"] for r in rows) for c in ZCUTS})
    # the same counts for stars that are not catalogued variables (the test-shard calibration's sample)
    nv = [r for r in rows if not r["known_var"]]
    out["trials_nonvar"] = sum(r["trials"] for r in nv)
    out.update({f"grey_z{c}_nonvar": sum(r[f"grey_z{c}"] for r in nv) for c in ZCUTS})
    return out


def run_calibration_shard(key: str, out: Path, input_dir: str | None = None, threads: int = 6) -> dict:
    """One calibration shard: inputs (live, or saved by search.py --save-input), CAL_SHUFFLES shuffles of every
    scored star including catalogued variables, canonical CSV out/<key>.calibration.csv and the shard answer
    out/<key>.calibration.answer.json (the name the reference client looks for next to the output; no candidates;
    summary = shard_summary)."""
    from opensetikit import canonical
    t0 = time.time()
    if input_dir:
        lc, sample = search.load_inputs(Path(input_dir), key)
    else:
        lc, sample, _info = search.fetch_shard(key, threads)
    rows: list[dict] = []
    res = calibrate(lc, sample, CAL_SHUFFLES, include_variables=True, per_star=rows)
    path = Path(out) / f"{key}.calibration.csv"
    canonical.write_canonical(path, rows, CAL_COLUMNS, id_key="source_id")
    release = search.DATA_RELEASE + (f" (local inputs {Path(input_dir).name}/{key}.*)" if input_dir else "")
    ans = canonical.shard_answer(path, int(len(lc["source_id"])), [], release, runtime_s=time.time() - t0,
                                 packages=("numpy", "pyarrow"))
    ans["summary"] = shard_summary(rows, res["transits"])
    (Path(out) / f"{key}.calibration.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{key}: calibration, {ans['summary']}, digest {ans['digest']}, {time.time() - t0:.1f} s")
    return ans


def pool(shards: list[dict], n_shards_full: int = 33470, expected: int = CAL_N) -> dict:
    """Pool settled calibration shards (GET /api/v1/admin/searches/<calibration search>/shards: rows with key,
    status and summary) and apply the pre-registered rule: Z_CUT stays 12 if the pooled 95% upper limit on grey
    false dips per star is at most TARGET there; otherwise it becomes the smallest of 15, 20, 30 that meets it;
    if none does, Z_CUT stays 12 and the expected number of false grey dips is published with the results."""
    ok = [s for s in shards if s.get("status") == "consensus" and isinstance(s.get("summary"), dict)]
    bad = sorted(str(s.get("key")) for s in shards if s not in ok)
    tot: dict[str, int] = {}
    for s in ok:
        for k, v in s["summary"].items():
            tot[k] = tot.get(k, 0) + int(v)
    trials, trials_nv = tot.get("trials", 0), tot.get("trials_nonvar", 0)
    by_cut, by_cut_nv = {}, {}
    for c in ZCUTS:
        g, gn = tot.get(f"grey_z{c}", 0), tot.get(f"grey_z{c}_nonvar", 0)
        by_cut[str(c)] = {"grey_false_dips": g, "rate_per_star": g / trials if trials else None,
                          "upper95_per_star": poisson_upper(g) / trials if trials else None}
        by_cut_nv[str(c)] = {"grey_false_dips": gn, "rate_per_star": gn / trials_nv if trials_nv else None,
                             "upper95_per_star": poisson_upper(gn) / trials_nv if trials_nv else None}
    meets = [c for c in ZCUTS if trials and by_cut[str(c)]["upper95_per_star"] <= TARGET]
    meets_nv = [c for c in ZCUTS if trials_nv and by_cut_nv[str(c)]["upper95_per_star"] <= TARGET]
    z_cut = meets[0] if meets else ZCUTS[0]
    stars_full = tot.get("stars", 0) / max(len(ok), 1) * n_shards_full
    r = by_cut[str(z_cut)]
    out = {"shards_pooled": len(ok), "shards_expected": expected, "shards_not_usable": bad, "totals": tot,
           "by_z_cut": by_cut, "by_z_cut_not_catalogued_variables": by_cut_nv, "target_per_star": TARGET, "z_cut": z_cut, "target_met": bool(meets),
           "z_cut_changes": z_cut != ZCUTS[0],
           "z_cut_if_variables_excluded": meets_nv[0] if meets_nv else ZCUTS[0],
           "target_met_if_variables_excluded": bool(meets_nv),
           "projected_scored_stars": round(stars_full),
           "expected_false_grey_dips_full_search": (r["rate_per_star"] or 0.0) * stars_full,
           "expected_false_grey_dips_full_search_upper95": (r["upper95_per_star"] or 0.0) * stars_full}
    if len(ok) < expected:
        out["warning"] = (f"only {len(ok)} of {expected} calibration shards are usable; the rule is pre-registered "
                          "for all 200: re-run the missing ones before applying it")
    gv = by_cut["12"]["grey_false_dips"] - by_cut_nv["12"]["grey_false_dips"]
    if trials and gv > by_cut_nv["12"]["grey_false_dips"]:
        out["caution"] = (f"{gv} of the {by_cut['12']['grey_false_dips']} grey false dips at Z >= 12 come from "
                          "catalogued variables. Scrambling an eclipsing binary puts its eclipse points next to each "
                          "other, and the calibration skips the fold test that removes periodic dips, so these counts "
                          "measure scrambled eclipses rather than false dips of the real pipeline. The rule above "
                          "follows the pre-registration as written (variables included); by_z_cut_not_catalogued_"
                          "variables gives the same rule on the other stars. Choosing between them is a decision for "
                          "the maintainers, to be recorded as a dated amendment before the full search.")
    if not meets:
        out["note"] = ("No Z_CUT in 12, 15, 20, 30 meets the target: Z_CUT stays 12, and the expected number of false "
                       "grey dips is published with the results; the 1e-8 criterion is reported as not met.")
    elif z_cut != ZCUTS[0]:
        out["note"] = (f"Z_CUT becomes {z_cut}: change Z_CUT in search.py to {float(z_cut)} with a dated amendment in "
                       "preregistration.md (a pipeline-patch), and freeze that version before the full search.")
    else:
        out["note"] = "Z_CUT stays 12: launch the full search on the frozen version as it is."
    return out


def _load_pool_file(path: str) -> list[dict]:
    """The admin endpoint's JSON ({"shards": [...]}), a list of such rows, or a list of shard answer files."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(d, dict) and "shards" in d:
        return d["shards"]
    if isinstance(d, list):
        return d
    raise ValueError(f"{path}: expected the output of GET /api/v1/admin/searches/<id>/shards")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard")
    ap.add_argument("--input", help="folder saved by search.py --save-input (else the inputs are fetched live)")
    ap.add_argument("--out", help="calibration shard mode: write out/<shard>.calibration.csv and the shard answer")
    ap.add_argument("--threads", type=int, default=6, help="parallel HTTP range requests to the CDN")
    ap.add_argument("-k", type=int, default=1000, help="shuffles per star (study mode)")
    ap.add_argument("--include-variables", action="store_true", help="study mode: also scramble catalogued variables")
    ap.add_argument("-o", "--output", help="study mode: write the result JSON here too")
    ap.add_argument("--keys", help="print the 200 calibration shard keys chosen from this shards.json")
    ap.add_argument("--pool", help="pool the settled calibration shards in this JSON file and apply the Z_CUT rule")
    a = ap.parse_args(argv)
    if a.keys:
        print(json.dumps(calibration_keys(json.loads(Path(a.keys).read_text(encoding="utf-8")))))
        return 0
    if a.pool:
        print(json.dumps(pool(_load_pool_file(a.pool)), indent=1))
        return 0
    if not a.shard:
        ap.error("--shard is required (or --keys / --pool)")
    if a.out:
        run_calibration_shard(a.shard, Path(a.out), a.input, a.threads)
        return 0
    if not a.input:
        ap.error("study mode needs --input (a folder saved by search.py --save-input); use --out for a calibration shard")
    t0 = time.time()
    lc, sample = search.load_inputs(Path(a.input), a.shard)
    res = {"shard": a.shard, **calibrate(lc, sample, a.k, include_variables=a.include_variables),
           "runtime_s": round(time.time() - t0, 1)}
    text = json.dumps(res, indent=1)
    print(text)
    if a.output:
        Path(a.output).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
