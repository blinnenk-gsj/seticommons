"""Flashes and timed signals in the ZTF public alert stream, replayed one night at a time (SETI Commons core search
core-rubin-live-broker-filter, archival version; slug alert-stream-flashes).

One shard is one UTC night of the ZTF public alert archive (key ztfa-YYYYMMDD, alertdata.py). Every alert of the
night is read; for each alerting object the night's latest alert (with its 30-day history) is tested by three
pre-registered rules (preregistration.md; the constants below must agree with it):

  A  ellipsoid_alert   a good positive alert within 2 arcsec of a star whose SETI-Ellipsoid crossing window
                       (ellipsoid.py, frozen star list) contains the night;
  B  periodic_tophat   a periodic, flat-topped brightening (both levels flat: reduced chi2 <= 3) in one band's
                       30-day forced photometry that beats a
                       constant, a sinusoid, a two-harmonic Fourier series and an RR Lyrae-like sawtooth by
                       Delta BIC > 30, with duty cycle <= 0.2 and high points in >= 3 cycles on >= 3 nights;
  C  single_band       >= 3 good detections in one band on >= 2 nights while >= 3 forced-photometry points in the
                       other band within 3 days are all consistent with zero, and the detected flux is >= 10 times
                       the other band's 3-sigma upper limit (a difference colour beyond 2.5 mag).

Rules B and C need forced photometry (fp_hists, alert schema 4.02, nights from 2023-10-17); on earlier nights only
rule A runs. The night's sky coverage is rebuilt from the alerts themselves: each ZTF quadrant (field, rcid) with
enough alerts gets a pixel-to-sky map, and an ellipsoid star counts as monitored if it falls on such a quadrant.

Usage (from this folder):
    python search.py --shard ztfa-20260827                        # live: stream the night from ztf.uw.edu
    python search.py --shard ztfa-20260827 --save-input cache     # also keep the compact alerts (cache/<key>.jsonl.gz)
    python search.py --shard ztfa-20260827 --input cache          # offline rerun, same digest
    python search.py --shard ztfa-20260827 --parallel 4           # faster download, needs disk for the night
Writes out/<shard>.csv (canonical output) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import alertdata   # noqa: E402
import ellipsoid   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DRB_MIN = 0.65          # deep real-bogus score of a good detection (rb if drb is missing)
SSO_RADIUS = 10.0       # arcsec: a detection this close to a known Solar System object is not used
MATCH_RADIUS = 2.0      # arcsec: rule A alert-to-star match (after proper motion to the alert epoch)
QUAD_MIN_ALERTS = 6     # alerts needed on a quadrant to map its footprint
QUAD_MIN_SPAN_PX = 500  # ... spread over at least this many pixels in x and in y
QUAD_MAX_RMS = 3.0      # arcsec: largest RMS residual of the quadrant pixel-to-sky fit
QUAD_NX, QUAD_NY = 3072, 3080
QUAD_AREA_DEG2 = 0.7473  # 3072 x 3080 pixels of 1.012 arcsec
NIGHT_SHIFT = 0.25      # distinct nights: floor(jd - 0.25) (Palomar nights run from JD .58 to 1.05)

C_MIN_DET = 3           # rule C: good detections in the varying band
C_MIN_SPAN = 0.5        # d: ... spanning at least this (so on >= 2 nights)
C_NEAR = 3.0            # d: other-band forced photometry within this of a detection
C_MIN_NEAR = 3          # other-band points needed
C_Z_NULL = 3.0          # every near other-band point must have |flux| < 3 sigma
C_RATIO = 10.0          # detected flux / other-band 3-sigma upper limit (2.5 mag)

B_MIN_PTS = 12          # rule B: forced-photometry points in the band
B_Z_HIGH = 5.0          # a high point
B_MIN_HIGH = 3          # high points needed, on >= 3 nights and in >= 3 cycles
B_PMIN = 0.05           # d
B_DUTY_MAX = 0.2
B_OFFSETS = (-0.15, -0.1, -0.05, 0.0, 0.05, 0.1, 0.15)   # trial periods (h_j - h_0) / (m + offset)
B_DBIC = 30.0
B_FLAT_RCHI2 = 3.0      # flat on-state and flat off-state: reduced chi2 of each level <= 3
B_FREQ_STEP = 0.1       # sinusoid grid step in units of 1 / span
B_SAW_RISE = 0.15       # sawtooth template: rise over 15% of the phase, linear decline over 85%
B_SAW_SHIFTS = 50

DATA_RELEASE = "ZTF public alert archive (ztf.uw.edu/alerts/public), alert schema 3.3/4.02; ellipsoid star list " \
               + ellipsoid.STAR_LIST_VERSION
OUT_COLUMNS = ["id", "rule", "class", "objectId", "source_id", "anchor", "ra", "dec", "jd", "band", "n_det",
               "n_pts", "n_high", "n_cycles", "n_near", "stat", "period_d", "duty", "flux_ujy", "other_ul_ujy",
               "t_cross_jd", "sigma_t_d", "monitored", "flags",
               "n_alerts", "n_objects", "n_fp_objects", "n_quadrants", "area_deg2", "median_diffmaglim"]
BAND = {1: "g", 2: "r", 3: "i"}


# ------------------------------------------------------------------ helpers

def mag_to_ujy(m):
    return 10 ** (-0.4 * (np.asarray(m, float) - 23.9))


def _f(v, default=np.nan):
    return default if v is None else float(v)


def good_detection(d: dict) -> bool:
    """A detection usable by rules A-C: positive difference, real-bogus score, no bad pixels, not a known SSO."""
    if d.get("isdiffpos") not in ("t", "1") or d.get("magpsf") is None:
        return False
    score = d.get("drb") if d.get("drb") is not None else d.get("rb")
    if score is None or score < DRB_MIN:
        return False
    if d.get("nbad") not in (None, 0):
        return False
    s = d.get("ssdistnr")
    return not (s is not None and 0 <= s <= SSO_RADIUS)


def night_index(jd):
    return np.floor(np.asarray(jd, float) - NIGHT_SHIFT).astype(int)


def jd_to_jyear(jd):
    return 2000.0 + (np.asarray(jd, float) - 2451545.0) / 365.25


def tangent(ra, dec, ra0, dec0):
    """Gnomonic projection (degrees) about (ra0, dec0)."""
    ra, dec, ra0, dec0 = map(np.radians, (np.asarray(ra, float), np.asarray(dec, float), ra0, dec0))
    cosc = np.sin(dec0) * np.sin(dec) + np.cos(dec0) * np.cos(dec) * np.cos(ra - ra0)
    xi = np.cos(dec) * np.sin(ra - ra0) / cosc
    eta = (np.cos(dec0) * np.sin(dec) - np.sin(dec0) * np.cos(dec) * np.cos(ra - ra0)) / cosc
    return np.degrees(xi), np.degrees(eta)


# ------------------------------------------------------------------ footprint: quadrants observed tonight

SLIM = ("candid", "jd", "fid", "field", "rcid", "ra", "dec", "xpos", "ypos", "diffmaglim", "magpsf", "isdiffpos",
        "drb", "rb", "nbad", "ssdistnr")


def slim(a: dict) -> dict:
    """The candidate fields rules A and the footprint need, with the objectId."""
    c = a["c"]
    return {**{k: c.get(k) for k in SLIM}, "objectId": a["objectId"]}


def quadrant_maps(cands: list[dict]) -> dict:
    """{(field, rcid): map} for quadrants with enough alerts; map = (ra0, dec0, A (2x3), jd_min, jd_max, maglim).
    cands: slim candidate dicts (slim())."""
    groups = defaultdict(list)
    for c in cands:
        if c.get("xpos") is None or c.get("field") is None:
            continue
        groups[(int(c["field"]), int(c["rcid"]))].append(c)
    maps = {}
    for q in sorted(groups):
        cs = groups[q]
        if len(cs) < QUAD_MIN_ALERTS:
            continue
        x = np.array([c["xpos"] for c in cs], float)
        y = np.array([c["ypos"] for c in cs], float)
        if np.ptp(x) < QUAD_MIN_SPAN_PX or np.ptp(y) < QUAD_MIN_SPAN_PX:
            continue
        ra = np.array([c["ra"] for c in cs], float)
        dec = np.array([c["dec"] for c in cs], float)
        i0 = int(np.argmin(np.hypot(x - QUAD_NX / 2, y - QUAD_NY / 2)))
        ra0, dec0 = ra[i0], dec[i0]
        xi, eta = tangent(ra, dec, ra0, dec0)
        m = np.column_stack([x, y, np.ones_like(x)])
        coef, *_ = np.linalg.lstsq(m, np.column_stack([xi, eta]), rcond=None)
        res = m @ coef - np.column_stack([xi, eta])
        rms = float(np.sqrt(np.mean(np.sum(res ** 2, axis=1)))) * 3600
        if rms > QUAD_MAX_RMS:
            continue
        jd = np.array([c["jd"] for c in cs], float)
        lim = np.array([_f(c.get("diffmaglim")) for c in cs], float)
        maps[q] = (ra0, dec0, coef.T.copy(), float(jd.min()), float(jd.max()),
                   float(np.nanmedian(lim)) if np.isfinite(lim).any() else np.nan)
    return maps


def on_quadrant(qmap, ra, dec) -> bool:
    ra0, dec0, a, *_ = qmap
    xi, eta = tangent(ra, dec, ra0, dec0)
    lin = a[:, :2]
    xy = np.linalg.solve(lin, np.array([float(xi), float(eta)]) - a[:, 2])
    return bool(0 <= xy[0] <= QUAD_NX and 0 <= xy[1] <= QUAD_NY)


# ------------------------------------------------------------------ rule A: SETI-Ellipsoid windows

def rule_a(cs: list[dict], maps: dict, stars: list[dict]) -> list[dict]:
    """cs: slim candidate dicts of every alert of the night."""
    if not cs or not maps:
        return []
    jd_lo = min(m[3] for m in maps.values())
    jd_hi = max(m[4] for m in maps.values())
    cand = [s for s in stars if s["t_lo_jd"] <= jd_hi and s["t_hi_jd"] >= jd_lo]
    if not cand:
        return []
    adec = np.array([c["dec"] for c in cs], float)
    order = np.argsort(adec, kind="stable")
    adec_s = adec[order]
    avec = ellipsoid.unit(np.array([c["ra"] for c in cs], float), adec)
    qkeys = sorted(maps)
    qcent = ellipsoid.unit(np.array([maps[q][0] for q in qkeys]), np.array([maps[q][1] for q in qkeys]))
    rows = []
    for s in cand:
        # position at the night's epoch (linear proper motion)
        dt = float(jd_to_jyear(0.5 * (jd_lo + jd_hi))) - s["ref_epoch"]
        dec = s["dec"] + s["pmdec"] * dt / 3.6e6
        ra = s["ra"] + s["pmra"] * dt / 3.6e6 / max(math.cos(math.radians(s["dec"])), 1e-6)
        v = ellipsoid.unit(ra, dec)
        near_q = [qkeys[i] for i in np.nonzero(qcent @ v > math.cos(math.radians(1.0)))[0]]
        mon = [q for q in near_q if maps[q][3] <= s["t_hi_jd"] and maps[q][4] >= s["t_lo_jd"]
               and on_quadrant(maps[q], ra, dec)]
        if not mon:
            continue
        lo, hi = np.searchsorted(adec_s, [dec - MATCH_RADIUS / 3600, dec + MATCH_RADIUS / 3600])
        idx = order[lo:hi]
        sep = np.degrees(np.arccos(np.clip(avec[idx] @ v, -1, 1))) * 3600 if len(idx) else np.array([])
        hits = [cs[i] for i, d in zip(idx, sep) if d <= MATCH_RADIUS and s["t_lo_jd"] <= cs[i]["jd"] <= s["t_hi_jd"]]
        good = [c for c in hits if good_detection(c)]
        best = max(good, key=lambda c: (-c["magpsf"], c["candid"])) if good else None
        rows.append({"id": f"A:{s['source_id']}:{s['anchor']}", "rule": "A",
                     "class": "ellipsoid_alert" if good else ("ellipsoid_other_alert" if hits else "ellipsoid_quiet"),
                     "source_id": f"gaia_dr4:{s['source_id']}", "anchor": s["anchor"], "ra": ra, "dec": dec,
                     "jd": best["jd"] if best else None, "band": BAND.get(best["fid"]) if best else None,
                     "n_det": len(good), "n_pts": len(hits), "objectId": None,
                     "flux_ujy": float(mag_to_ujy(best["magpsf"])) if best else None,
                     "t_cross_jd": s["t_cross_jd"], "sigma_t_d": s["sigma_t_d"], "monitored": True,
                     "_objectIds": sorted({c["objectId"] for c in good})})
    for r in rows:
        ids = r.pop("_objectIds")
        r["objectId"] = ids[0] if ids else None
    return rows


# ------------------------------------------------------------------ light curves of one object

def light_curves(a: dict):
    """Detections (all bands) and forced photometry from the alert's own quadrant, as numpy arrays."""
    c = a["c"]
    dets = [c] + list(a.get("prv") or [])
    seen, det = set(), []
    for d in dets:
        if d.get("candid") in seen or d.get("magpsf") is None:
            continue
        seen.add(d.get("candid"))
        sign = 1.0 if d.get("isdiffpos") in ("t", "1") else -1.0
        f = float(mag_to_ujy(d["magpsf"]))
        det.append((d["jd"], d["fid"], sign * f, f * 0.4 * math.log(10) * _f(d.get("sigmapsf"), 0.0),
                    good_detection(d)))
    det.sort()
    fp = {}
    for p in a.get("fp") or []:
        if str(p.get("procstatus")) != "0":   # (alertdata.compact keeps the alert's own quadrant only)
            continue
        fl, un, zp = p.get("forcediffimflux"), p.get("forcediffimfluxunc"), p.get("magzpsci")
        if fl is None or un is None or zp is None or not (math.isfinite(fl) and math.isfinite(un)) or un <= 0 \
                or fl <= -99999:
            continue
        s = 10 ** (-0.4 * (zp - 23.9))
        fp[round(p["jd"], 6)] = (p["jd"], p["fid"], fl * s, un * s)
    fpl = [fp[k] for k in sorted(fp)]
    return det, fpl


# ------------------------------------------------------------------ rule C: single-band variability

def rule_c(a: dict, det, fp) -> list[dict]:
    rows = []
    fp_t = np.array([p[0] for p in fp], float)
    fp_b = np.array([p[1] for p in fp], int)
    fp_f = np.array([p[2] for p in fp], float)
    fp_s = np.array([p[3] for p in fp], float)
    for band in (1, 2, 3):
        gd = [d for d in det if d[1] == band and d[4]]
        if len(gd) < C_MIN_DET:
            continue
        t = np.array([d[0] for d in gd])
        if t.max() - t.min() < C_MIN_SPAN:
            continue
        others = [b for b in (1, 2, 3) if b != band and np.any(fp_b == b)]
        if not others:
            continue
        flux_x = float(np.median([d[2] for d in gd]))
        best = None
        for ob in others:
            sel = fp_b == ob
            dist = np.min(np.abs(fp_t[sel][:, None] - t[None, :]), axis=1)
            near = dist <= C_NEAR
            n_near = int(near.sum())
            if n_near < C_MIN_NEAR:
                continue
            f, s = fp_f[sel][near], fp_s[sel][near]
            z = f / s
            w = 1 / s ** 2
            mean = float(np.sum(w * f) / np.sum(w))
            err = float(1 / math.sqrt(np.sum(w)))
            ul = max(mean, 0.0) + 3 * err
            ob_det = any(d[1] == ob and d[4] and t.min() - C_NEAR <= d[0] <= t.max() + C_NEAR for d in det)
            nulls = bool(np.all(np.abs(z) < C_Z_NULL)) and not ob_det
            ratio = flux_x / ul if ul > 0 else float("inf")
            cls = "single_band" if (nulls and ratio >= C_RATIO) else ("other_band_null" if nulls else "multi_band")
            r = {"band": BAND[band], "n_near": n_near, "other_ul_ujy": ul, "stat": ratio, "class": cls,
                 "flags": f"other={BAND[ob]};max_abs_z={float(np.max(np.abs(z))):.2f}"}
            rank = (cls == "single_band", ratio)
            if best is None or rank > best[0]:
                best = (rank, r)
        if best is None:
            continue
        r = best[1]
        c = a["c"]
        rows.append({"id": f"C:{a['objectId']}:{BAND[band]}", "rule": "C", "objectId": a["objectId"],
                     "source_id": f"ztf:{a['objectId']}", "ra": c["ra"], "dec": c["dec"], "jd": c["jd"],
                     "n_det": len(gd), "flux_ujy": flux_x, **r})
    return rows


# ------------------------------------------------------------------ rule B: periodic top-hat brightenings

def _wls_chi2(design: np.ndarray, f: np.ndarray, w: np.ndarray) -> float:
    sw = np.sqrt(w)
    coef, *_ = np.linalg.lstsq(design * sw[:, None], f * sw, rcond=None)
    return float(np.sum(w * (f - design @ coef) ** 2))


def _sinusoid_grid(t, f, w, freqs):
    """chi2 of offset + sinusoid at each frequency (vectorised weighted least squares)."""
    ph = 2 * np.pi * freqs[:, None] * t[None, :]
    c, s = np.cos(ph), np.sin(ph)
    W = w[None, :]
    # normal equations for [1, cos, sin]
    a11 = np.full(len(freqs), float(np.sum(w))); a12 = np.sum(W * c, axis=1); a13 = np.sum(W * s, axis=1)
    a22 = np.sum(W * c * c, axis=1); a23 = np.sum(W * c * s, axis=1); a33 = np.sum(W * s * s, axis=1)
    b1 = np.full(len(freqs), float(np.sum(w * f))); b2 = np.sum(W * c * f, axis=1); b3 = np.sum(W * s * f, axis=1)
    A = np.stack([np.stack([a11, a12, a13], -1), np.stack([a12, a22, a23], -1), np.stack([a13, a23, a33], -1)], -2)
    B = np.stack([b1, b2, b3], -1)
    A = A + np.eye(3)[None] * 1e-12 * a11[:, None, None]
    coef = np.linalg.solve(A, B[..., None])[..., 0]
    model = coef[:, 0:1] + coef[:, 1:2] * c + coef[:, 2:3] * s
    return np.sum(W * (f[None, :] - model) ** 2, axis=1)


def _fourier2_chi2(t, f, w, freq):
    p = 2 * np.pi * freq * t
    d = np.column_stack([np.ones_like(t), np.cos(p), np.sin(p), np.cos(2 * p), np.sin(2 * p)])
    return _wls_chi2(d, f, w)


def _saw_chi2(t, f, w, period):
    best = np.inf
    for k in range(B_SAW_SHIFTS):
        ph = ((t / period) + k / B_SAW_SHIFTS) % 1.0
        shape = np.where(ph < B_SAW_RISE, ph / B_SAW_RISE, 1 - (ph - B_SAW_RISE) / (1 - B_SAW_RISE))
        best = min(best, _wls_chi2(np.column_stack([np.ones_like(t), shape]), f, w))
    return best


def tophat_fit(t, f, s):
    """Best periodic top-hat (brightening) over the trial periods. Returns dict or None."""
    z = f / s
    hi = np.nonzero(z >= B_Z_HIGH)[0]
    if len(hi) < B_MIN_HIGH or len(np.unique(night_index(t[hi]))) < B_MIN_HIGH:
        return None
    span = float(t.max() - t.min())
    h0 = t[hi[0]]
    nights = night_index(t[hi])
    j_other = [int(hi[k]) for k in range(1, len(hi)) if nights[k] != nights[0]]
    pairs = sorted({j_other[0], int(hi[-1])}) if j_other else []
    trials = set()
    for j in pairs:
        delta = float(t[j] - h0)
        for m in range(1, int(delta / B_PMIN) + 1):
            for off in B_OFFSETS:
                if m + off <= 0:
                    continue
                p = delta / (m + off)
                if B_PMIN <= p <= span / 2:
                    trials.add(round(p, 9))
    if not trials:
        return None
    w = 1 / s ** 2
    th = t[hi]
    P = np.array(sorted(trials))[:, None]                      # (nP, 1)
    ph = ((th[None, :] - h0) / P) % 1.0                        # phases of the high points
    srt = np.sort(ph, axis=1)
    gaps = np.diff(np.concatenate([srt, srt[:, :1] + 1.0], axis=1), axis=1)
    g = np.argmax(gaps, axis=1)
    width = 1.0 - gaps[np.arange(len(P)), g]
    start = srt[np.arange(len(P)), (g + 1) % srt.shape[1]][:, None]
    inside = ((t[None, :] - h0) / P - start) % 1.0 <= width[:, None] + 1e-12
    cyc = np.floor((th[None, :] - h0) / P - start + 1e-9)
    cs = np.sort(cyc, axis=1)
    n_cyc = 1 + np.sum(np.diff(cs, axis=1) != 0, axis=1)
    n_in = inside.sum(axis=1)
    n_out = len(t) - n_in
    W = w[None, :]
    sw_in = np.sum(W * inside, axis=1)
    sw_out = np.sum(W * ~inside, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        a_in = np.sum(W * f * inside, axis=1) / sw_in
        a_out = np.sum(W * f * ~inside, axis=1) / sw_out
        chi_in = np.sum(W * inside * (f[None, :] - a_in[:, None]) ** 2, axis=1)
        chi_out = np.sum(W * ~inside * (f[None, :] - a_out[:, None]) ** 2, axis=1)
        ok = ((width <= B_DUTY_MAX) & (n_cyc >= B_MIN_HIGH) & (n_out >= 2) & (a_in > a_out)
              & (chi_in / np.maximum(n_in - 1, 1) <= B_FLAT_RCHI2) & (chi_out / (n_out - 1) <= B_FLAT_RCHI2))
    if not ok.any():
        return None
    chi2 = np.where(ok, chi_in + chi_out, np.inf)
    i = int(np.argmin(chi2))   # ties: the shortest period (trials are sorted)
    return {"chi2": float(chi2[i]), "period": float(P[i, 0]), "duty": float(width[i]), "n_cycles": int(n_cyc[i]),
            "amp": float(a_in[i] - a_out[i]), "n_in": int(n_in[i])}


def b_test(t, f, s):
    """Rule B on one band's forced photometry. Returns a dict (class, dbic, period, ...) or None if not eligible."""
    if len(t) < B_MIN_PTS:
        return None
    hi = f / s >= B_Z_HIGH
    if hi.sum() < B_MIN_HIGH or len(np.unique(night_index(t[hi]))) < B_MIN_HIGH:
        return None
    n = len(t)
    th = tophat_fit(t, f, s)
    if th is None:
        return {"class": "no_flat_tophat", "n": n, "n_high": int(hi.sum()), "dbic": None, "period": None,
                "duty": None, "n_cycles": None, "amp": None, "alt": None}
    w = 1 / s ** 2
    span = float(t.max() - t.min())
    tt = t - t.min()
    chi_const = float(np.sum(w * (f - np.sum(w * f) / np.sum(w)) ** 2))
    freqs = np.arange(0.5 / span, 1 / B_PMIN, B_FREQ_STEP / span)
    chis = _sinusoid_grid(tt, f, w, freqs)
    fbest = float(freqs[int(np.argmin(chis))])
    chi_sin = float(chis.min())
    f_th = 1 / th["period"]
    chi_f2 = min(_fourier2_chi2(tt, f, w, q) for q in (fbest, fbest / 2, f_th, f_th / 2))
    chi_saw = min(_saw_chi2(tt, f, w, 1 / q) for q in (fbest, f_th))
    ln = math.log(n)
    bic = {"const": chi_const + 1 * ln, "sinusoid": chi_sin + 4 * ln, "fourier2": chi_f2 + 6 * ln,
           "sawtooth": chi_saw + 4 * ln}
    bic_th = th["chi2"] + 5 * ln
    alt = min(bic, key=lambda k: (bic[k], k))
    dbic = bic[alt] - bic_th
    return {**th, "n": n, "dbic": dbic, "alt": alt, "n_high": int(np.sum(f / s >= B_Z_HIGH)),
            "class": "periodic_tophat" if dbic > B_DBIC else "tophat_not_preferred"}


def rule_b(a: dict, fp) -> list[dict]:
    rows = []
    c = a["c"]
    for band in (1, 2, 3):
        pts = [p for p in fp if p[1] == band]
        if len(pts) < B_MIN_PTS:
            continue
        t = np.array([p[0] for p in pts]); f = np.array([p[2] for p in pts]); s = np.array([p[3] for p in pts])
        r = b_test(t, f, s)
        if r is None:
            continue
        rows.append({"id": f"B:{a['objectId']}:{BAND[band]}", "rule": "B", "class": r["class"],
                     "objectId": a["objectId"], "source_id": f"ztf:{a['objectId']}", "ra": c["ra"], "dec": c["dec"],
                     "jd": c["jd"], "band": BAND[band], "n_pts": r["n"], "n_high": r["n_high"],
                     "n_cycles": r["n_cycles"], "stat": r["dbic"], "period_d": r["period"], "duty": r["duty"],
                     "flux_ujy": r["amp"], "flags": f"best_alternative={r['alt']}" if r["alt"] else None})
    return rows


# ------------------------------------------------------------------ one shard

def latest_per_object(alerts: list[dict]) -> list[dict]:
    best = {}
    for a in alerts:
        k = a["objectId"]
        if k not in best or (a["c"]["jd"], a["c"]["candid"]) > (best[k]["c"]["jd"], best[k]["c"]["candid"]):
            best[k] = a
    return [best[k] for k in sorted(best)]


def object_flags(c: dict) -> str:
    f = []
    if c.get("neargaiabright") is not None and 0 <= c["neargaiabright"] <= 20 and \
            c.get("maggaiabright") is not None and 0 < c["maggaiabright"] < 12:
        f.append("bright_star_20as")
    s = c.get("ssdistnr")
    if s is not None and 0 <= s <= SSO_RADIUS:
        f.append("known_sso")
    if c.get("sgscore1") is not None and c.get("distpsnr1") is not None and 0 <= c["distpsnr1"] <= 1.5:
        f.append("ps1_star" if c["sgscore1"] >= 0.5 else "ps1_galaxy")
    return ";".join(f)


def object_rows(a: dict) -> tuple[bool, list[dict]]:
    """Rules B and C on one alert (with its history). Returns (has forced photometry, rows)."""
    if not a.get("fp"):
        return False, []
    s = a["c"].get("ssdistnr")
    if s is not None and 0 <= s <= SSO_RADIUS:
        return True, []
    det, fp = light_curves(a)
    flags = object_flags(a["c"])
    rows = rule_c(a, det, fp) + rule_b(a, fp)
    for r in rows:
        r["flags"] = ";".join(x for x in (r.get("flags"), flags) if x)
    return True, rows


def run_shard(alerts, stars: list[dict]) -> tuple[list[dict], dict]:
    """alerts: any iterable of compact alerts (a list, or alertdata.iter_night / iter_compact as they stream).
    Alerts are kept by candid, so an alert seen twice (a restarted download) counts once. Rules B and C run on
    each object's latest alert of the night (largest jd, then candid); rule A and the footprint use every alert."""
    cands: dict = {}
    latest: dict = {}
    for a in alerts:
        c = a["c"]
        cands[c["candid"]] = slim(a)
        key = (c["jd"], c["candid"])
        prev = latest.get(a["objectId"])
        if prev is not None and prev[0] >= key:
            continue
        latest[a["objectId"]] = (key, *object_rows(a))
    cs = [cands[k] for k in sorted(cands)]
    maps = quadrant_maps(cs)
    rows = rule_a(cs, maps, stars)
    for oid in sorted(latest):
        rows += latest[oid][2]
    n_fp = sum(1 for v in latest.values() if v[1])
    lims = [m[5] for m in maps.values() if np.isfinite(m[5])]
    summary = {"n_alerts": len(cs), "n_objects": len(latest), "n_fp_objects": n_fp, "n_quadrants": len(maps),
               "area_deg2": round(len(maps) * QUAD_AREA_DEG2, 3),
               "median_diffmaglim": float(np.median(lims)) if lims else None}
    counts = defaultdict(int)
    for r in rows:
        counts[f"{r['rule']}:{r['class']}"] += 1
    summary.update({"n_" + k.replace(":", "_"): v for k, v in sorted(counts.items())})
    summary["n_A_monitored"] = sum(1 for r in rows if r["rule"] == "A")
    return rows, summary


CANDIDATE_CLASSES = ("ellipsoid_alert", "periodic_tophat", "single_band")


def _clean(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, np.floating):
        return _clean(float(v))
    if isinstance(v, np.integer):
        return int(v)
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--out", default="out")
    ap.add_argument("--input", help="folder with <key>.jsonl.gz saved by --save-input (offline)")
    ap.add_argument("--save-input", help="folder to keep the compact alerts of the night")
    ap.add_argument("--parallel", type=int, default=0,
                    help="download with N parallel range requests to a temporary file (needs disk for the whole "
                         "night); default 0 streams one connection with no disk use. Same result either way.")
    args = ap.parse_args(argv)
    t0, cpu0 = time.time(), time.process_time()
    key = args.shard
    alertdata.night_of(key)
    stars = ellipsoid.load_list()
    dl = {"bytes": 0, "seconds": 0.0}
    writer = None
    if args.input:
        alerts = alertdata.iter_compact(Path(args.input) / f"{key}.jsonl.gz")
    else:
        alerts = alertdata.iter_night(key, dl, parallel=args.parallel, tmpdir=args.out)
        if args.save_input:
            writer = alertdata.CompactWriter(Path(args.save_input) / f"{key}.jsonl.gz")

            def _tee(it):
                for a in it:
                    writer.write(a)
                    yield a
            alerts = _tee(alerts)
    rows, summary = run_shard(alerts, stars)
    if writer:
        writer.close()
    if not args.input:
        print(f"downloaded {dl['bytes'] / 1e6:.1f} MB, {dl['alerts']} alerts in {dl['seconds']} s "
              f"({dl['bad_members']} unreadable members)", flush=True)
    srow = {"id": f"S:{key}", "rule": "S", "class": "night_summary", **{k: summary[k] for k in
            ("n_alerts", "n_objects", "n_fp_objects", "n_quadrants", "area_deg2", "median_diffmaglim")}}
    rows = [{k: _clean(r.get(k)) for k in OUT_COLUMNS} for r in rows + [srow]]
    out = Path(args.out)
    csv_path = out / f"{key}.csv"
    canonical.write_canonical(csv_path, rows, OUT_COLUMNS, id_key="id")
    flagged = [r for r in rows if r["class"] in CANDIDATE_CLASSES]
    order = {c: i for i, c in enumerate(CANDIDATE_CLASSES)}
    flagged.sort(key=lambda r: (order[r["class"]], -(r["stat"] or 0), r["id"]))
    cands = [canonical.candidate(r["id"], score=float(r["stat"] or 0), ra=r["ra"], dec=r["dec"],
                                 epoch=float(jd_to_jyear(r["jd"])) if r["jd"] else None, source_id=r["source_id"],
                                 rule=r["rule"], **{"class": r["class"]}, objectId=r["objectId"], band=r["band"],
                                 jd=r["jd"], period_d=r["period_d"], anchor=r["anchor"], flags=r["flags"])
             for r in flagged]
    cands = [{k: v for k, v in c.items() if v is not None} for c in cands]
    ans = canonical.shard_answer(csv_path, summary["n_alerts"], cands, DATA_RELEASE, runtime_s=time.time() - t0,
                                 packages=("numpy", "fastavro"))
    ans["summary"] = {k: v for k, v in summary.items() if v is not None}
    ans["summary"]["download_mb"] = round(dl["bytes"] / 1e6, 1)
    ans["summary"]["cpu_s"] = round(time.process_time() - cpu0, 1)
    (out / f"{key}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{key}: {summary['n_alerts']} alerts, {summary['n_objects']} objects ({summary['n_fp_objects']} with "
          f"forced photometry), {summary['n_quadrants']} quadrants; {len(rows) - 1} rows, {len(flagged)} candidates; "
          f"digest {ans['digest']}; {time.time() - t0:.1f} s wall, {time.process_time() - cpu0:.1f} s CPU")
    return 0


if __name__ == "__main__":
    sys.exit(main())
