"""Aperiodic grey dips in Gaia DR4 per-transit G, BP and RP photometry (SETI Commons problem r2-art-gaia-dr4-grey-dips).

One shard is one Gaia DR4 bulk epoch-photometry file (key ep-<region>-<sector>-<file>, e.g. ep-0102-001-003).
For the stars of that file that pass the pre-registered sample cuts (gaiadr4.gaia_source, fetched by TAP for the
file's source_id range), the pipeline reads the per-transit G, BP and RP fluxes from the bulk file and looks for
dips: runs of at least two consecutive transits that are each at least Z_EACH sigma low in G, with a mean G depth
of at least DEPTH_MIN. It then tests whether the dip is grey (BP and RP depths equal within errors, and equal to
the G depth), whether the star's other low points fold onto a period, and whether Gaia already classifies the
star as variable. The exact test and thresholds are in preregistration.md; the numbers there and here must agree.

Usage (from this folder):
    python search.py --shard ep-0102-001-003                     # live: CDN bulk file + Gaia TAP
    python search.py --shard ep-0102-001-003 --save-input cache  # also keep the inputs for offline reruns
    python search.py --shard ep-0102-001-003 --input cache       # offline, from the saved inputs
Writes out/<shard>.csv (canonical output, one row per scored star) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import dr4data   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("Gaia DR4 (2026-12-02): bulk EpochPhotometry VOParquet files (cdn.gea.esac.esa.int/Gaia/gdr4/) "
                "and gaiadr4.gaia_source / vari_eclipsing_binary / ap_xp via the ESA Gaia archive TAP service")
EPOCH = 2017.5               # gaiadr4.gaia_source.ref_epoch
G_MIN, G_MAX = 10.0, 16.0    # sample: phot_g_mean_mag range
RUWE_MAX = 1.4
IPD_MULTI_MAX = 2            # ipd_frac_multi_peak (per cent of windows with more than one peak)
N_GOOD_MIN = 20              # good transits (G, BP and RP all usable) needed to score a star
G_NOBS_MIN = 5               # of the 9 AF CCDs in a transit
PROC_BAD_MASK = 0xC800       # transit_proc_flags bits 11, 14, 15: dead pixel columns, centroid problems, attitude
                             # (bit 13, anomalously high samples, is set on 99-100% of transits of G < 12 stars;
                             # bit 12, anomalously low samples, on <= 0.7% per magnitude bin and is not significantly
                             # more often low on the test shard, 2 of 179; neither is used)
ACQ_BAD_MASK = 0x100F        # transit_acq_flags bits 0-3: BP/RP window missing or truncated; bit 12: AF windows
                             # trimmed (amendment 2026-12-09: on the test shard its 91 good transits are 3 sigma
                             # low 48% of the time, against 0.7% for all others, all within TCB days 1926.50-1927.08)
DUP_DT = 0.01                # days: a good transit within this of the previous good transit of the same star is
                             # the same transit recorded twice and is dropped (amendment 2026-12-09; real transits
                             # are at least the 106.5-minute field-of-view spacing apart, duplicates < 0.0003 d)
IPD_MULTI_CODES = (1, 2, 3)  # transit_proc_flags bits 0-3: multiple-source IPD (a neighbour in the window)
Z_EACH = 3.0                 # every transit of a dip is at least this many sigma low in G
GAP_MAX = 30.0               # days: consecutive low transits further apart than this are separate dips
DEPTH_MIN = 0.01             # weighted mean fractional G depth of a dip
Z_CUT = 12.0                 # dip statistic threshold, checked on time-scrambled light curves (calibrate.py)
GREY_POWER = 0.16            # colour test is decisive only if sigma(dBP - dRP) <= GREY_POWER * dG
GREY_NSIG = 2.0              # grey if |dBP - dRP| <= GREY_NSIG * sigma
XP_G_NSIG = 3.0              # G depth must lie between the BP and RP depths within XP_G_NSIG sigma (else the
                             # dip is "g_only": not seen in BP/RP, an artefact class)
FOLD_PMIN = 0.2              # days: shortest trial period of the fold test
FOLD_HALF_MIN = 0.05         # days: minimum half-width of the in-phase window
COMMON_WINDOW = 0.02         # days: other stars observed within +-0.02 d were seen in the same scan
COMMON_P = 1e-3              # a dip transit shared by more low stars than Poisson(p0 * n_observed) allows at
                             # P < COMMON_P marks the dip as a common-epoch artefact

# Gaia DR4 additional epoch flux errors (e-/s), added in quadrature to the catalogue errors, by magnitude (bin
# centres; interpolate, clamp at the ends). Source: "Gaia DR4 coefficients for photometric error
# renormalisation", ESA/Gaia/DPAC/CU5, S. Ahmed and D. W. Evans,
# https://www.cosmos.esa.int/web/gaia/dr4-coefficients-for-photometric-error-renormalization (Gaia data licence).
_ADD_G = (np.arange(3.25, 20.76, 0.5), [
    9645255.81, 4716708.36, 2091572.59, 1293194.08, 943889.25, 252593.14, 132208.55, 68155.38, 42074.37, 23574.28,
    16118.60, 9553.61, 4747.74, 2809.87, 1814.93, 1061.60, 1028.58, 523.82, 194.42, 128.56, 119.87, 74.29, 48.71,
    32.88, 21.65, 15.20, 10.96, 8.46, 6.48, 5.20, 4.15, 3.43, 2.75, 2.32, 2.07, 1.81])
_ADD_BP = (np.arange(3.75, 23.26, 0.5), [
    19426921.15, 5812866.97, 1007602.16, 482891.30, 339043.90, 212646.73, 138220.90, 65142.76, 37810.91, 23392.85,
    13380.89, 7718.90, 4743.81, 2773.31, 1359.26, 812.62, 521.73, 314.52, 212.79, 154.56, 116.50, 93.70, 79.22,
    69.22, 62.49, 57.67, 54.08, 52.64, 51.56, 48.87, 44.66, 41.47, 40.16, 39.78, 39.48, 37.12, 37.35, 37.01,
    35.12, 44.33])
_ADD_RP = (np.array([2.25 + 0.5 * i for i in range(38)] + [22.25]), [
    15862090.22, 8230901.46, 3201793.41, 2886741.30, 2013711.73, 1172694.77, 532412.69, 270382.45, 143885.91,
    83293.16, 48584.08, 21452.01, 8348.20, 4563.79, 2325.17, 1170.70, 726.29, 462.90, 300.58, 207.79, 143.95,
    106.43, 84.53, 71.92, 62.18, 57.77, 54.38, 53.50, 51.35, 50.62, 49.54, 41.57, 40.26, 39.98, 39.47, 39.34,
    39.97, 40.57, 48.22])

SAMPLE_COLUMNS = ["source_id", "ra", "dec", "l", "b", "phot_g_mean_mag", "phot_bp_mean_mag", "phot_rp_mean_mag",
                  "bp_rp", "parallax", "parallax_over_error", "ruwe", "ipd_frac_multi_peak", "phot_variable_flag",
                  "phot_variable_best_class", "teff", "logg", "eb_source_id", "radius_gspphot", "radius_flame"]
OUT_COLUMNS = ["source_id", "phot_g_mean_mag", "bp_rp", "n_good", "scatter_g", "z_dip", "n_dip", "t_start",
               "span_d", "depth_g", "depth_bp", "depth_rp", "sigma_bp_rp", "colour_class", "n_dips", "n_isolated",
               "periodic", "common_p", "common_epoch", "known_var", "candidate"]


def sample_adql(lo: int, hi: int) -> str:
    """The pre-registered sample for one shard: gaia_source stars in the file's source_id range."""
    return ("SELECT g.source_id, g.ra, g.dec, g.l, g.b, g.phot_g_mean_mag, g.phot_bp_mean_mag, g.phot_rp_mean_mag, "
            "g.bp_rp, g.parallax, g.parallax_over_error, g.ruwe, g.ipd_frac_multi_peak, g.phot_variable_flag, "
            "g.phot_variable_best_class, g.teff, g.logg, eb.source_id AS eb_source_id, "
            "ap.radius_gspphot, ap.radius_flame "
            "FROM gaiadr4.gaia_source AS g "
            "LEFT OUTER JOIN gaiadr4.vari_eclipsing_binary AS eb ON eb.source_id = g.source_id "
            "LEFT OUTER JOIN gaiadr4.ap_xp AS ap ON ap.source_id = g.source_id "
            f"WHERE g.source_id BETWEEN {int(lo)} AND {int(hi)} "
            f"AND g.phot_g_mean_mag BETWEEN {G_MIN} AND {G_MAX} AND g.ruwe <= {RUWE_MAX} "
            f"AND g.ipd_frac_multi_peak <= {IPD_MULTI_MAX} "
            "AND g.phot_bp_mean_mag IS NOT NULL AND g.phot_rp_mean_mag IS NOT NULL "
            "ORDER BY g.source_id")


# ------------------------------------------------------------------ helpers

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def add_error(band: str, mag: float) -> float:
    x, y = {"g": _ADD_G, "bp": _ADD_BP, "rp": _ADD_RP}[band]
    return float(np.interp(mag, x, y))


def good_transits(lc: dict) -> np.ndarray:
    """Boolean mask of usable transits (all three bands), the pre-registered per-transit quality cuts."""
    proc = lc["transit_proc_flags"].astype(np.int64) & 0xFFFF
    acq = lc["transit_acq_flags"].astype(np.int64) & 0xFFFF
    ok = (proc & PROC_BAD_MASK) == 0
    ok &= ~np.isin(proc & 0xF, IPD_MULTI_CODES)
    ok &= (acq & ACQ_BAD_MASK) == 0
    ok &= np.nan_to_num(lc["g_n_obs"].astype(float), nan=0) >= G_NOBS_MIN
    for b in ("g", "bp", "rp"):
        f, e = lc[f"{b}_flux"].astype(float), lc[f"{b}_flux_error"].astype(float)
        ok &= np.isfinite(f) & np.isfinite(e) & (f > 0) & (e > 0)
    ok &= np.isfinite(lc["g_obs_time"].astype(float))
    return ok


def band_model(flux: np.ndarray, err: np.ndarray, add: float):
    """Fractional depth (1 - F/median), its per-transit sigma and the robust scatter for one band.
    sigma_i^2 = (err_i^2 + add^2)/median^2 + s_x^2, where s_x is the star's scatter in excess of the errors."""
    med = float(np.median(flux))
    d = 1.0 - flux / med
    e2 = (err * err + add * add) / (med * med)
    s_tot = 1.4826 * float(np.median(np.abs(d - np.median(d))))
    s_x2 = max(0.0, s_tot * s_tot - float(np.median(e2)))
    return d, np.sqrt(e2 + s_x2), s_tot


def run_table(z: np.ndarray, gapok: np.ndarray):
    """Label runs of consecutive low transits (z >= Z_EACH, neighbours <= GAP_MAX apart) in each row of z (K x n).
    Returns labels (K x n, 0 = not in a run, labels unique across rows)."""
    low = z >= Z_EACH
    start = low.copy()
    if z.shape[1] > 1:
        start[:, 1:] = low[:, 1:] & ~(low[:, :-1] & gapok[None, :])
    lab = np.cumsum(start.ravel()).reshape(z.shape) * low
    return lab


def best_dip(z, d, w, gapok):
    """For each row of (z, d, w) (K x n: G significance, G depth, G weight 1/sigma^2): the best eligible dip.
    Returns (zbest (K,), label of the best run (K,), labels, per-label n, Z, depth, number of eligible runs (K,))."""
    lab = run_table(z, gapok)
    nl = int(lab.max())
    K = z.shape[0]
    zbest = np.zeros(K)
    best = np.zeros(K, dtype=np.int64)
    neli = np.zeros(K, dtype=np.int64)
    if nl == 0:
        return zbest, best, lab, None, None, None, neli
    fl, m = lab.ravel(), lab.ravel() > 0
    n = np.bincount(fl[m], minlength=nl + 1)
    sz = np.bincount(fl[m], weights=z.ravel()[m], minlength=nl + 1)
    swd = np.bincount(fl[m], weights=(w * d).ravel()[m], minlength=nl + 1)
    sw = np.bincount(fl[m], weights=w.ravel()[m], minlength=nl + 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        Z = np.where(n > 0, sz / np.sqrt(np.maximum(n, 1)), 0.0)
        depth = np.where(sw > 0, swd / sw, 0.0)
    eligible = (n >= 2) & (depth >= DEPTH_MIN)
    row = np.zeros(nl + 1, dtype=np.int64)
    row[fl[m]] = (np.nonzero(m)[0] // z.shape[1])
    for k in np.nonzero(eligible)[0]:     # few eligible runs: a loop is fine and keeps ties deterministic
        r = row[k]
        neli[r] += 1
        if Z[k] > zbest[r]:
            zbest[r], best[r] = Z[k], k
    return zbest, best, lab, n, Z, depth, neli


def fold_periodic(t, z, in_run, span, t_mid, T):
    """Fold test: is there a trial period at which at least two low transits from other cycles fall in phase with
    the dip and at least half of the in-phase transits outside the dip are low? Returns (periodic, best period)."""
    others = (~in_run) & (z >= Z_EACH)
    if others.sum() < 2:
        return False, None
    half = max(span / 2.0, FOLD_HALF_MIN)
    tt, low = t[~in_run], (z[~in_run] >= Z_EACH)
    fmin, fmax = 1.0 / max(T, 2 * FOLD_PMIN), 1.0 / FOLD_PMIN
    step = 1.0 + half / (2.0 * max(T, 1.0))           # phase drift over the baseline <= half the window
    nf = int(math.log(fmax / fmin) / math.log(step)) + 1
    freqs = fmin * step ** np.arange(nf)
    dt = tt - t_mid
    for chunk in range(0, nf, 4096):
        f = freqs[chunk:chunk + 4096][:, None]
        ph = dt[None, :] * f
        cyc = np.rint(ph)
        inph = np.abs(ph - cyc) <= half * f            # |time offset from the nearest dip repeat| <= half
        inph &= cyc != 0
        nin = inph.sum(1)
        nlow = (inph & low[None, :]).sum(1)
        ok = (nlow >= 2) & (2 * nlow >= nin)
        if ok.any():
            for i in np.nonzero(ok)[0]:
                cycles = np.unique(cyc[i][inph[i] & low])
                if len(cycles) >= 2:
                    return True, float(1.0 / f[i, 0])
    return False, None


def colour_class(dg, sg, dbp, sbp, drp, srp, power: float = GREY_POWER):
    """The pre-registered colour test of a dip (works on numbers or numpy arrays). Depths are fractional (positive =
    fainter), sigmas their errors. Order: untestable, g_only, red, blue, grey."""
    dg, sg, dbp, sbp, drp, srp = (np.asarray(x, dtype=float) for x in (dg, sg, dbp, sbp, drp, srp))
    D, sD = dbp - drp, np.hypot(sbp, srp)
    tol = XP_G_NSIG * np.hypot(sg, np.maximum(sbp, srp))
    outside = (dg < np.minimum(dbp, drp) - tol) | (dg > np.maximum(dbp, drp) + tol)
    return np.select([sD > power * dg, outside, D > GREY_NSIG * sD, D < -GREY_NSIG * sD],
                     ["untestable", "g_only", "red", "blue"], "grey")


def analyse_star(t, lc_bands: dict, mags: dict, with_fold: bool = True) -> dict | None:
    """Score one star. t: transit times (days, sorted); lc_bands: {'g': (flux, err), 'bp': ..., 'rp': ...} for the
    good transits; mags: mean G, BP, RP magnitudes (for the additional errors). None if too few transits."""
    n = len(t)
    if n < N_GOOD_MIN:
        return None
    model = {b: band_model(f, e, add_error(b, mags[b])) for b, (f, e) in lc_bands.items()}
    dG, sG, scat = model["g"]
    zG = dG / sG
    gapok = np.diff(t) <= GAP_MAX
    zb, best, lab, nrun, Z, depth, neli = best_dip(zG[None, :], dG[None, :], (1.0 / sG ** 2)[None, :], gapok)
    n_iso = int(((zG >= Z_EACH) & (lab[0] > 0) & (nrun[lab[0]] < 2)).sum()) if nrun is not None else 0
    out = {"n_good": n, "scatter_g": scat, "z_dip": None, "n_dip": None, "t_start": None, "span_d": None,
           "depth_g": None, "depth_bp": None, "depth_rp": None, "sigma_bp_rp": None, "colour_class": "none",
           "n_dips": int(neli[0]), "n_isolated": n_iso, "periodic": None, "z_g": zG}
    if zb[0] <= 0:
        return out
    k = int(best[0])
    in_run = lab[0] == k
    tr = t[in_run]
    res = {}
    for b in ("g", "bp", "rp"):
        d, s, _ = model[b]
        wb = 1.0 / s[in_run] ** 2
        res[b] = (float(np.sum(wb * d[in_run]) / np.sum(wb)), float(1.0 / math.sqrt(np.sum(wb))))
    (dg, sg), (dbp, sbp), (drp, srp) = res["g"], res["bp"], res["rp"]
    D, sD = dbp - drp, math.hypot(sbp, srp)
    cls = str(colour_class(dg, sg, dbp, sbp, drp, srp))
    span = float(tr[-1] - tr[0])
    out.update(z_dip=float(zb[0]), n_dip=int(in_run.sum()), t_start=float(tr[0]), span_d=span, depth_g=dg,
               depth_bp=dbp, depth_rp=drp, sigma_bp_rp=sD, colour_class=cls, run_times=tr)
    if with_fold and zb[0] >= Z_CUT:
        per, _p = fold_periodic(t, zG, in_run, span, 0.5 * (tr[0] + tr[-1]), float(t[-1] - t[0]))
        out["periodic"] = bool(per)
    return out


def known_variable(star: dict) -> bool:
    return bool(str(star.get("phot_variable_best_class") or "").strip()) or bool(str(star.get("eb_source_id") or "").strip())


def is_candidate(r: dict, known: bool) -> bool:
    # A catalogued variable is not excluded (decision of 2026-12-07): a grey (achromatic), non-periodic dip seen in
    # at least two transits is worth vetting even if Gaia classed the star as variable; known_var goes to vetters.
    return (r["z_dip"] is not None and r["z_dip"] >= Z_CUT and r["colour_class"] == "grey"
            and r["periodic"] is False and r.get("common_epoch") is False)


class EpochContext:
    """Which transits of the shard's other stars were low at the same time (the same Gaia scan): a dip that many
    stars share is an instrumental or calibration effect, not a property of one star."""

    def __init__(self, times: list, zs: list, sids: list):
        T = np.concatenate(times) if times else np.zeros(0)
        Z = np.concatenate(zs) if zs else np.zeros(0)
        S = np.concatenate([np.full(len(t), s, dtype=np.int64) for t, s in zip(times, sids)]) if times else np.zeros(0, np.int64)
        o = np.argsort(T, kind="stable")
        self.T, self.low, self.S = T[o], (Z[o] >= Z_EACH), S[o]
        self.p0 = float(self.low.mean()) if len(T) else 0.0

    def worst(self, run_times, sid: int) -> tuple[float, int, int]:
        """Smallest Poisson probability, over the dip's transits, of seeing at least the observed number of other
        stars low within +-COMMON_WINDOW days; with that transit's (n_low, n_observed)."""
        best = (1.0, 0, 0)
        for x in run_times:
            a = np.searchsorted(self.T, x - COMMON_WINDOW)
            b = np.searchsorted(self.T, x + COMMON_WINDOW, side="right")
            other = self.S[a:b] != sid
            n_obs = len(np.unique(self.S[a:b][other]))
            n_low = len(np.unique(self.S[a:b][other & self.low[a:b]]))
            p = poisson_sf(n_low, self.p0 * n_obs)
            if best[2] == 0 or p < best[0]:
                best = (p, n_low, n_obs)
        return best

    def judge(self, r: dict, sid: int) -> None:
        """Adds common_p and common_epoch to a scored row that has a dip above Z_CUT."""
        if r.get("z_dip") is None or r["z_dip"] < Z_CUT:
            r["common_p"], r["common_epoch"] = None, None
            return
        p, _nl, _no = self.worst(r["run_times"], sid)
        r["common_p"], r["common_epoch"] = p, bool(p < COMMON_P)


def poisson_sf(k: int, lam: float) -> float:
    """P(N >= k) for N ~ Poisson(lam)."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    term, cdf = math.exp(-lam), 0.0
    for i in range(k):
        cdf += term
        term *= lam / (i + 1)
    return max(0.0, 1.0 - cdf)


# ------------------------------------------------------------------ shard I/O

def drop_duplicates(sid: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Mask (on rows sorted by source_id, then time) that keeps the first of each group of transits of one star
    less than DUP_DT apart. DR4 bulk files repeat some transits (same star, times within 0.0003 d, mostly within
    1e-12 d; G fluxes of good pairs equal to 0.3%): counted twice, one low transit would pass as a two-transit dip."""
    keep = np.ones(len(sid), dtype=bool)
    if len(sid) > 1:
        keep[1:] = ~((sid[1:] == sid[:-1]) & (np.diff(t) < DUP_DT))
    return keep


def group_light_curves(lc: dict, sample_ids) -> dict:
    """{source_id: (times, {band: (flux, err)})} for sample stars, good transits only (duplicates dropped),
    time-sorted."""
    ok = good_transits(lc) & np.isin(lc["source_id"], np.asarray(sorted(sample_ids), dtype=np.int64))
    sid = lc["source_id"][ok].astype(np.int64)
    t = lc["g_obs_time"][ok].astype(float)
    order = np.lexsort((t, sid))
    keep = drop_duplicates(sid[order], t[order])
    order = order[keep]
    sid, t = sid[order], t[order]
    cols = {b: (lc[f"{b}_flux"][ok].astype(float)[order], lc[f"{b}_flux_error"][ok].astype(float)[order])
            for b in ("g", "bp", "rp")}
    out = {}
    if len(sid) == 0:
        return out
    cuts = np.nonzero(np.diff(sid))[0] + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(sid)]):
        out[int(sid[a])] = (t[a:b], {k: (v[0][a:b], v[1][a:b]) for k, v in cols.items()})
    return out


def star_mags(s: dict) -> dict:
    return {"g": _f(s["phot_g_mean_mag"]), "bp": _f(s["phot_bp_mean_mag"]), "rp": _f(s["phot_rp_mean_mag"])}


def score_shard(lc: dict, sample: list[dict], with_fold: bool = True, return_context: bool = False):
    """One output row per sample star with at least N_GOOD_MIN good transits (and the EpochContext if asked)."""
    stars = {int(s["source_id"]): s for s in sample}
    curves = group_light_curves(lc, stars)
    rows, times, zs, sids = [], [], [], []
    for sid in sorted(curves):
        s = stars[sid]
        t, bands = curves[sid]
        r = analyse_star(t, bands, star_mags(s), with_fold)
        if r is None:
            continue
        times.append(t)
        zs.append(r.pop("z_g"))
        sids.append(sid)
        rows.append({"source_id": sid, "phot_g_mean_mag": star_mags(s)["g"], "bp_rp": _f(s.get("bp_rp")), **r,
                     "known_var": known_variable(s)})
    ctx = EpochContext(times, zs, sids)
    for r in rows:
        ctx.judge(r, r["source_id"])
        r["candidate"] = is_candidate(r, r["known_var"])
        r.pop("run_times", None)
    return (rows, ctx, curves) if return_context else rows


def save_inputs(folder: Path, key: str, lc: dict, sample: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with gzip.open(folder / f"{key}.lc.csv.gz", "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(dr4data.LC_COLUMNS)
        cols = [lc[c] for c in dr4data.LC_COLUMNS]
        for i in range(len(cols[0])):
            w.writerow([repr(float(c[i])) if c.dtype.kind == "f" else int(c[i]) if c.dtype.kind in "iu" else c[i]
                        for c in cols])
    with open(folder / f"{key}.sample.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SAMPLE_COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(sample)


def load_inputs(folder: Path, key: str):
    with gzip.open(Path(folder) / f"{key}.lc.csv.gz", "rt", newline="", encoding="utf-8") as f:
        rd = csv.reader(f)
        head = next(rd)
        data = list(zip(*rd)) or [[] for _ in head]
    lc = {}
    for c, vals in zip(head, data):
        if c in ("source_id", "g_n_obs", "transit_acq_flags", "transit_proc_flags"):
            lc[c] = np.array([int(v) if v not in ("", "nan") else 0 for v in vals], dtype=np.int64)
        else:
            lc[c] = np.array([float(v) if v != "" else np.nan for v in vals], dtype=float)
    with open(Path(folder) / f"{key}.sample.csv", newline="", encoding="utf-8") as f:
        sample = list(csv.DictReader(f))
    return lc, sample


def fetch_shard(key: str, threads: int = 6):
    """Live inputs of one shard: (light curves of sample stars, sample rows, info)."""
    spec = dr4data.parse_key(key)
    t0 = time.time()
    # footer first: the file's own source_id range bounds the TAP query
    lc_all, info = dr4data.read_epoch_photometry(spec["url"], None, threads=threads)
    info["lc_seconds"] = round(time.time() - t0, 1)
    lo, hi = info["source_id_min"], info["source_id_max"]
    if not (spec["region_source_id_min"] <= lo <= hi <= spec["region_source_id_max"]):
        raise RuntimeError(f"file source_id range {lo}-{hi} is outside its HEALPix region {spec['region']}")
    t1 = time.time()
    sample = dr4data.tap_query(sample_adql(lo, hi))
    info["tap_seconds"] = round(time.time() - t1, 1)
    info["sample_rows"] = len(sample)
    ids = np.asarray(sorted(int(s["source_id"]) for s in sample), dtype=np.int64)
    keep = np.isin(lc_all["source_id"], ids)
    lc = {c: v[keep] for c, v in lc_all.items()}
    info.update(spec=spec, file_sources=int(len(np.unique(lc_all["source_id"]))))
    return lc, sample, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.lc.csv.gz and <shard>.sample.csv saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=6, help="parallel HTTP range requests to the CDN")
    a = ap.parse_args(argv)
    t0 = time.time()
    info = {}
    if a.input:
        lc, sample = load_inputs(Path(a.input), a.shard)
    else:
        lc, sample, info = fetch_shard(a.shard, a.threads)
        if a.save_input:
            save_inputs(Path(a.save_input), a.shard, lc, sample)
    rows = score_shard(lc, sample)
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="source_id")
    stars = {int(s["source_id"]): s for s in sample}
    cands = sorted((r for r in rows if r["candidate"]), key=lambda r: (-r["z_dip"], r["source_id"]))
    cands = [canonical.candidate(
        r["source_id"], r["z_dip"], _f(stars[r["source_id"]]["ra"]), _f(stars[r["source_id"]]["dec"]), EPOCH,
        f"gaia_dr4:{r['source_id']}", phot_g_mean_mag=r["phot_g_mean_mag"], bp_rp=r["bp_rp"],
        depth_g=r["depth_g"], depth_bp=r["depth_bp"], depth_rp=r["depth_rp"], sigma_bp_rp=r["sigma_bp_rp"],
        t_start_tcb=r["t_start"], span_d=r["span_d"], n_dip=r["n_dip"], n_dips=r["n_dips"],
        radius_gspphot=_f(stars[r["source_id"]].get("radius_gspphot")), b=_f(stars[r["source_id"]].get("b")))
        for r in cands]
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/{a.shard}.*)" if a.input else "")
    n_rows = int(len(lc["source_id"]))
    ans = canonical.shard_answer(path, n_rows, cands, release, runtime_s=time.time() - t0,
                                 packages=("numpy", "pyarrow"))
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    counts = {}
    for r in rows:
        if r["z_dip"] is not None and r["z_dip"] >= Z_CUT:
            counts[r["colour_class"]] = counts.get(r["colour_class"], 0) + 1
    print(f"{a.shard}: {len(sample)} sample stars, {n_rows} transit rows, {len(rows)} scored, "
          f"{sum(r['z_dip'] is not None for r in rows)} with an eligible dip, "
          f"{sum(1 for r in rows if r['z_dip'] is not None and r['z_dip'] >= Z_CUT)} above Z_CUT {counts}, "
          f"{len(cands)} candidates, digest {ans['digest']}, {time.time() - t0:.1f} s")
    if info:
        print("fetch: " + json.dumps({k: v for k, v in info.items() if k != "spec"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
