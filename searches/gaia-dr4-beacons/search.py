"""Flashes and pulsing beacons among Gaia DR4 short-timescale variables (SETI Commons core search
core-gaia-dr4-short-timescale-beacon-prefilter).

One shard is one Gaia DR4 Golden-sample per-CCD photometry file (key cc-<region>-<sector>-<file>, e.g.
cc-0102-001-003; G < 16 sources, one row per field-of-view transit with the SM flux and nine AF CCD fluxes about
4.86 s apart). For the shard's source_id interval the pipeline

1. fetches every row of gaiadr4.vari_short_timescale (the "short-timescale" table, 8.4 million sources) with its
   gaia_source, vari_eclipsing_binary, vari_flaring_star and spurious_signal columns, and gives each a fixed
   catalogue score (short characteristic timescale, large amplitude, low per-FoV Abbe value, frequency away from
   Gaia scan-law aliases);
2. for the short-timescale sources in the file (G < 16) and for a fixed 10% control set of the file's other
   sources, builds a per-CCD noise model, then looks for flashes (2-3 consecutive AF CCDs significantly bright
   against the transit's own robust trend line) and for a pulse train phased at the catalogue frequency;
3. tests each flash against the shard's other stars seen in the same scan (common-epoch test) and against the
   per-CCD processing flags.

The exact test and thresholds are in preregistration.md; the numbers there and here must agree.

Usage (from this folder):
    python search.py --shard cc-0102-001-003                     # live: CDN bulk file + Gaia TAP
    python search.py --shard cc-0102-001-003 --save-input cache  # also keep the inputs for offline reruns
    python search.py --shard cc-0102-001-003 --input cache       # offline, from the saved inputs
Writes out/<shard>.csv (canonical output, one row per short-timescale source and control source) and
out/<shard>.answer.json (shard answer).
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
DATA_RELEASE = ("Gaia DR4 (2026-12-02): bulk Golden_sample/EpochPhotometryCcdGoldenSample VOParquet files "
                "(cdn.gea.esac.esa.int/Gaia/gdr4/) and gaiadr4.vari_short_timescale / gaia_source / "
                "vari_eclipsing_binary / vari_flaring_star / spurious_signal via the ESA Gaia archive TAP service")
EPOCH = 2017.5                 # gaiadr4.gaia_source.ref_epoch
N_AF = 9
# Time of AF1..AF9 after sm_obs_time, seconds, by field of view (median of af_obs_time - sm_obs_time measured on
# cc-0102-001-003; 98% of transits within +0.01/-0.01 s, 1% up to +2 s). The CCD times are not read from the file
# (af_obs_time is the largest column); they are only used for folding and for the common-epoch window.
AF_OFFSET_S = {1: 9.915 + 4.860 * np.arange(N_AF), 2: 5.060 + 4.860 * np.arange(N_AF)}

# per-CCD quality (index 0 = SM, 1..9 = AF1..AF9)
CCD_ACQ_BAD = 0x80 | 0x10 | 0x08 | 0x04 | 0x01   # window missing, samples eliminated, AOCS update, multiple gate,
                                                 # abnormal charge injection
CCD_PROC_BAD = 0x0020 | 0x0400 | 0x1000          # IPD not available, no window, odd background
IPD_OK = (0, 4, 9)                               # ccd_proc_flags bits 0-3: success, max iterations, odd-LSF success
PHOT_CCD_BAD = 0x0002 | 0x0008 | 0x0020 | 0x0100  # predicted position failed, no calibration, calibration failure,
                                                  # satellite event
CCD_PROC_NOTE = 0x0040 | 0x0080 | 0x0100 | 0x4000  # cosmetic sample, cosmic removed, saturation removed, non-target
                                                   # source masked: kept, but a flash on such a CCD is "flagged"
TRANSIT_PROC_BAD = 0x8000 | 0x4000 | 0x0800      # attitude problem, initial-centroid problem, dead pixel columns
IPD_MULTI_CODES = (1, 2, 3)                      # transit_proc_flags bits 0-3: multiple-source window
N_CCD_MIN = 7                  # usable AF CCDs needed in a transit
N_TRANSIT_MIN = 20             # usable transits needed to score a source
S_FLOOR = 1e-3                 # floor on the per-CCD fractional scatter
Z_EACH = 4.0                   # each CCD of an event is at least this many sigma from the transit's trend line
FLASH_LEN = (2, 3)             # a flash is a run of 2 or 3 consecutive AF CCDs (about 5-15 s)
Z_REPEAT = 15.0                # a "repeating flash": clean flashes with min z >= 15 in >= 2 different transits
                               # (z_flash2, the second-strongest, >= Z_REPEAT)
Z_SINGLE = 100.0               # a single clean flash is a candidate only if its min z >= 100 (calibration may raise it)
COMMON_WINDOW_S = 60.0         # other transits of the shard within +-60 s were taken in the same scan
COMMON_P = 1e-3                # flash-class events in that window above Poisson at P < 1e-3: common-epoch artefact
FOLD_HARMONICS = (0.5, 1.0, 2.0)
PULSE_W = 0.02                 # phase window of the pulse-train test (duty cycle <= 2%)
PULSE_K_MIN = 3                # events (in different transits) needed in the window
ZF_CUT = 6.0                   # pulse-train statistic -log10(trial-corrected p) threshold for a candidate
ALIAS_FREQS = (4.0, 13.5211)   # c/d: Gaia spin (6 h) and the 106.5-min field-of-view spacing; and their harmonics
ALIAS_TOL = 0.05               # c/d
CONTROL_PER_MILLE = 100        # 10% of the file's other sources are controls (fixed hash of source_id)
EXCLUDED_CLASSES = ("ECL", "RR", "RRAB", "RRC", "RRD", "DSCT|SXPHE", "DSCT", "FLARE")   # phot_variable_best_class
G_ZERO = 25.6874               # G zero point, only to give control sources a magnitude from their median flux

VST_COLUMNS = ["source_id", "amplitude_estimate", "number_of_fov_transits", "mean_of_fov_abbe_values",
               "variogram_num_points", "variogram_char_timescales", "variogram_values", "frequency", "ra", "dec",
               "l", "b", "phot_g_mean_mag", "bp_rp", "parallax", "ruwe", "unreliable_astrometry",
               "phot_variable_best_class", "eb_source_id", "num_flares", "phot_g_scanangle_sig24",
               "phot_g_corr_ipd"]
OUT_COLUMNS = ["source_id", "role", "phot_g_mean_mag", "bp_rp", "frequency", "tau_min_d", "amplitude_estimate",
               "abbe", "score_cat", "alias", "excluded_class", "astrometry_ok", "n_transits", "noise_ccd",
               "z_flash", "z_flash2", "z_flash_raw", "n_flash", "n_flash_clean", "n_flash_rep", "flash_len", "flash_ccd", "flash_amp",
               "flash_time", "flash_flagged", "common_p", "flash_edge", "z_neg_flash", "z_neg_flash2", "z_neg_flash_raw",
               "n_neg_flash", "n_neg_flash_clean", "n_neg_flash_rep", "z_fold", "fold_freq", "fold_k", "candidate", "candidate_type"]


def vst_adql(lo: int, hi: int) -> str:
    """The short-timescale rows of the shard's source_id interval with the columns the tests use."""
    return ("SELECT v.source_id, v.amplitude_estimate, v.number_of_fov_transits, v.mean_of_fov_abbe_values, "
            "v.variogram_num_points, v.variogram_char_timescales, v.variogram_values, v.frequency, g.ra, g.dec, "
            "g.l, g.b, g.phot_g_mean_mag, g.bp_rp, g.parallax, g.ruwe, g.unreliable_astrometry, "
            "g.phot_variable_best_class, eb.source_id AS eb_source_id, fl.num_flares, "
            "ss.phot_g_scanangle_sig24, ss.phot_g_corr_ipd "
            "FROM gaiadr4.vari_short_timescale AS v JOIN gaiadr4.gaia_source AS g ON g.source_id = v.source_id "
            "LEFT OUTER JOIN gaiadr4.vari_eclipsing_binary AS eb ON eb.source_id = v.source_id "
            "LEFT OUTER JOIN gaiadr4.vari_flaring_star AS fl ON fl.source_id = v.source_id "
            "LEFT OUTER JOIN gaiadr4.spurious_signal AS ss ON ss.source_id = v.source_id "
            f"WHERE v.source_id BETWEEN {int(lo)} AND {int(hi)} ORDER BY v.source_id")


# ------------------------------------------------------------------ helpers

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def is_control(source_id: np.ndarray) -> np.ndarray:
    """The fixed 10% control set: a multiplicative hash of source_id (Fibonacci hashing, 64-bit wrap)."""
    h = (np.asarray(source_id, dtype=np.uint64) * np.uint64(11400714819323198485)) >> np.uint64(54)
    return (h.astype(np.int64) * 1000 // 1024) < CONTROL_PER_MILLE


def is_alias(f: float | None) -> bool:
    if f is None or f <= 0:
        return False
    for base in ALIAS_FREQS:
        n = round(f / base)
        if n >= 1 and abs(f - n * base) <= ALIAS_TOL:
            return True
    return False


def tau_min(s) -> float | None:
    """Shortest characteristic timescale (days) from the TAP string '(0.176, 0.426)'."""
    vals = [_f(x) for x in str(s or "").strip("()[] ").replace(";", ",").split(",")]
    vals = [x for x in vals if x is not None and x > 0]
    return min(vals) if vals else None


def catalogue_score(tau: float | None, amp: float | None, abbe: float | None, alias: bool) -> float | None:
    """Fixed catalogue score (higher = more flash- or beacon-like): -log10(tau_min / 1 d) + log10(amp / 0.1 mag)
    + 2 (1 - Abbe) - 1 if the frequency is a scan-law alias."""
    if tau is None or amp is None or amp <= 0 or abbe is None:
        return None
    return -math.log10(tau) + math.log10(amp / 0.1) + 2.0 * (1.0 - abbe) - (1.0 if alias else 0.0)


def excluded_class(r: dict) -> str:
    """Why a short-timescale source is outside the candidate sample by its known class ('' if it is not)."""
    c = str(r.get("phot_variable_best_class") or "").strip().upper()
    if c in EXCLUDED_CLASSES:
        return c
    if str(r.get("eb_source_id") or "").strip():
        return "EB_TABLE"
    if str(r.get("num_flares") or "").strip():
        return "FLARING_TABLE"
    return ""


def grouped_median(gid: np.ndarray, x: np.ndarray, ngroups: int) -> np.ndarray:
    """Median of x per group (NaN ignored; NaN for an empty group). gid are 0..ngroups-1."""
    ok = np.isfinite(x)
    g, v = gid[ok], x[ok]
    o = np.lexsort((v, g))
    g, v = g[o], v[o]
    cnt = np.bincount(g, minlength=ngroups)
    start = np.r_[0, np.cumsum(cnt)[:-1]]
    out = np.full(ngroups, np.nan)
    has = cnt > 0
    lo = start[has] + (cnt[has] - 1) // 2
    hi = start[has] + cnt[has] // 2
    out[has] = 0.5 * (v[lo] + v[hi])
    return out


def usable_ccds(lc: dict) -> np.ndarray:
    """n x 9 mask of usable AF fluxes, the pre-registered per-CCD and per-transit cuts."""
    af = lc["af_flux"]
    acq = lc["ccd_acq_flags"][:, 1:1 + N_AF]
    proc = lc["ccd_proc_flags"][:, 1:1 + N_AF]
    phot = lc["phot_ccd_proc_flags"][:, 1:1 + N_AF]
    ok = np.isfinite(af) & (af > 0)
    ok &= (acq >= 0) & ((acq & CCD_ACQ_BAD) == 0)
    ok &= (proc >= 0) & np.isin(proc & 0xF, IPD_OK) & ((proc & CCD_PROC_BAD) == 0)
    ok &= (phot >= 0) & ((phot & PHOT_CCD_BAD) == 0)
    tp = lc["transit_proc_flags"].astype(np.int64) & 0xFFFF
    tr = ((tp & TRANSIT_PROC_BAD) == 0) & ~np.isin(tp & 0xF, IPD_MULTI_CODES) & (((tp >> 4) & 7) != 0)
    tr &= np.isfinite(lc["sm_obs_time"])
    ok &= tr[:, None]
    ok &= (ok.sum(1) >= N_CCD_MIN)[:, None]
    return ok


def theil_sen(y: np.ndarray, chunk: int = 100_000) -> tuple[np.ndarray, np.ndarray]:
    """Robust line y = a + b (k - 4) per row over the 9 CCD positions k = 0..8 (NaN = unusable), in row chunks."""
    import warnings
    i, j = np.triu_indices(N_AF, 1)
    kk = np.arange(N_AF) - 4
    a = np.empty(len(y))
    b = np.empty(len(y))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for s in range(0, len(y), chunk):
            yy = y[s:s + chunk]
            with np.errstate(invalid="ignore"):
                slopes = (yy[:, j] - yy[:, i]) / (j - i)
            bb = np.nanmedian(slopes, axis=1)
            b[s:s + chunk] = bb
            a[s:s + chunk] = np.nanmedian(yy - bb[:, None] * kk, axis=1)
    return a, b


def residuals(lc: dict, ok: np.ndarray, gid: np.ndarray, ngroups: int):
    """Per-CCD significance z (n x 9; NaN = unusable) and each source's median per-CCD scatter."""
    af = np.where(ok, lc["af_flux"], np.nan)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        m = np.nanmedian(af, axis=1)
    q = af / m[:, None]
    off = np.stack([grouped_median(gid, q[:, k], ngroups) for k in range(N_AF)], axis=1)   # groups x 9
    y = q / off[gid]
    del q, af
    a, b = theil_sen(y)
    e = y - (a[:, None] + b[:, None] * (np.arange(N_AF) - 4))
    del y
    s = np.stack([grouped_median(gid, np.abs(e[:, k]), ngroups) for k in range(N_AF)], axis=1) * 1.4826
    s = np.maximum(np.nan_to_num(s, nan=np.inf), S_FLOOR)
    z = e / s[gid]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        noise = np.nanmedian(np.where(np.isfinite(s), s, np.nan), axis=1)
    return z, e, noise


def run_events(z: np.ndarray, sign: float = 1.0):
    """Maximal runs of consecutive AF CCDs with sign*z >= Z_EACH in each transit. Returns, per transit, the best run
    of each length class: dict cls -> (Z, length, start) arrays with Z = 0 where there is none; Z is the smallest
    sign*z in the run. Classes: 'single'
    (1 CCD), 'flash' (FLASH_LEN), 'broad' (longer)."""
    hi = np.nan_to_num(sign * z, nan=-np.inf) >= Z_EACH
    zz = np.nan_to_num(sign * z, nan=0.0)
    n = len(z)
    best = {c: (np.zeros(n), np.zeros(n, dtype=np.int64), np.full(n, -1, dtype=np.int64))
            for c in ("single", "flash", "broad")}
    counts = {c: np.zeros(n, dtype=np.int64) for c in best}
    for L in range(1, N_AF + 1):
        cls = "single" if L == 1 else ("flash" if L in FLASH_LEN else "broad")
        for s0 in range(0, N_AF - L + 1):
            run = hi[:, s0:s0 + L].all(1)
            if s0 > 0:
                run &= ~hi[:, s0 - 1]
            if s0 + L < N_AF:
                run &= ~hi[:, s0 + L]
            if not run.any():
                continue
            Z = zz[:, s0:s0 + L].min(1)          # the run's weakest CCD: robust to one large outlier
            counts[cls] += run
            Zb, Lb, Sb = best[cls]
            upd = run & (Z > Zb)
            Zb[upd], Lb[upd], Sb[upd] = Z[upd], L, s0
    return best, counts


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


def binom_sf(k: int, n: int, q: float) -> float:
    """P(X >= k) for X ~ Binomial(n, q)."""
    if k <= 0:
        return 1.0
    if k > n or q <= 0:
        return 0.0
    if q >= 1:
        return 1.0
    lq, l1q = math.log(q), math.log1p(-q)
    terms = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lq + (n - i) * l1q
             for i in range(k, n + 1)]
    m = max(terms)
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def pulse_train(ev_t: np.ndarray, sample_t: np.ndarray, freq: float | None) -> tuple[float, float | None, int]:
    """Pulse-train test: do the source's bright events (one per transit) cluster in phase at FOLD_HARMONICS x freq?
    For each event as the start of a phase window of width PULSE_W, k = events in the window and q = share of the
    source's usable CCD samples in it; p = P(Binomial(n_events, q) >= k), k >= PULSE_K_MIN. Returns
    (Z_fold = -log10(min p x n_events x len(FOLD_HARMONICS)), frequency, k), or (0, None, 0)."""
    n = len(ev_t)
    if n < PULSE_K_MIN or not freq or freq <= 0 or len(sample_t) == 0:
        return 0.0, None, 0
    best_p, best_f, best_k = 1.0, None, 0
    for h in FOLD_HARMONICS:
        f = freq * h
        pe = np.sort(np.mod(ev_t * f, 1.0))
        ps = np.sort(np.mod(sample_t * f, 1.0))
        pe2, ps2 = np.r_[pe, pe + 1.0], np.r_[ps, ps + 1.0]
        k = np.searchsorted(pe2, pe + PULSE_W, side="left") - np.arange(n)
        ns = np.searchsorted(ps2, pe + PULSE_W, side="left") - np.searchsorted(ps2, pe, side="left")
        q = ns / len(ps)
        for i in np.argsort(-k, kind="stable"):
            if k[i] < PULSE_K_MIN:
                break
            p = binom_sf(int(k[i]), n, float(q[i]))
            if p < best_p:
                best_p, best_f, best_k = p, f, int(k[i])
    if best_f is None:
        return 0.0, None, 0
    return float(-math.log10(max(best_p * n * len(FOLD_HARMONICS), 1e-300))), best_f, best_k


# ------------------------------------------------------------------ the shard

def flash_events(zs: np.ndarray, sign: float, lc: dict, t_ccd: np.ndarray) -> dict:
    """Every transit's best flash-class run of one sign, with its time, flags and length (arrays over events)."""
    best, _cnt = run_events(zs, sign)
    Z, L, S = best["flash"]
    j = np.nonzero(Z > 0)[0]
    L, S = L[j], S[j]
    note = np.zeros(len(j), dtype=bool)
    for d in range(max(FLASH_LEN)):
        inside = d < L
        k = np.minimum(S + d, N_AF - 1)
        note |= inside & ((lc["ccd_proc_flags"][j, 1 + k] & CCD_PROC_NOTE) != 0)
    return {"row": j, "z": Z[j], "len": L, "start": S, "t": t_ccd[j, S], "flagged": note}


def score_shard(lc: dict, vst: list[dict], return_detail: bool = False):
    """Rows for every short-timescale source of the interval and every control source of the file."""
    sid_all = lc["source_id"].astype(np.int64)
    order = np.lexsort((lc["sm_obs_time"], sid_all))
    lc = {k: v[order] for k, v in lc.items()}
    sid_all = lc["source_id"].astype(np.int64)
    uniq, gid = np.unique(sid_all, return_inverse=True)
    ng = len(uniq)
    ok = usable_ccds(lc)
    z, e, noise = residuals(lc, ok, gid, ng)
    n_tr = np.bincount(gid, weights=ok.any(1), minlength=ng).astype(np.int64)
    fov = (1 + ((lc["transit_id"].astype(np.int64) >> 15) & 3)).astype(np.int64)
    t0 = lc["sm_obs_time"].astype(float)
    offs = np.where((fov == 2)[:, None], AF_OFFSET_S[2][None, :], AF_OFFSET_S[1][None, :])
    t_ccd = t0[:, None] + offs / 86400.0
    zs = np.where(ok & (n_tr[gid] >= N_TRANSIT_MIN)[:, None], z, np.nan)   # only scored sources take part

    ev = {+1: flash_events(zs, +1.0, lc, t_ccd), -1: flash_events(zs, -1.0, lc, t_ccd)}
    # common-epoch context: the shard's scored transits in time order, and which have a flash-class event of either
    # sign. A flash is a common-epoch artefact if the other transits within +-COMMON_WINDOW_S hold more events than
    # Poisson(p0 x n_observed) allows at P < COMMON_P (p0: the shard's share of transits with an event).
    scored = np.isfinite(zs).any(1)
    has_ev = np.zeros(len(t0), dtype=bool)
    has_ev[ev[1]["row"]] = True
    has_ev[ev[-1]["row"]] = True
    ct = t0[scored]
    co = np.argsort(ct, kind="stable")
    ct, ch = ct[co], has_ev[scored][co]
    cum = np.r_[0, np.cumsum(ch)]
    p0 = float(ch.mean()) if len(ch) else 0.0
    for s_ in (1, -1):
        E = ev[s_]
        lo_ = np.searchsorted(ct, t0[E["row"]] - COMMON_WINDOW_S / 86400.0)
        hi_ = np.searchsorted(ct, t0[E["row"]] + COMMON_WINDOW_S / 86400.0, side="right")
        n_obs = hi_ - lo_ - 1                     # minus the transit itself
        n_ev = cum[hi_] - cum[lo_] - 1
        E["common_p"] = np.array([poisson_sf(int(k), p0 * int(n)) for k, n in zip(n_ev, n_obs)])
        E["clean"] = (~E["flagged"]) & (E["common_p"] >= COMMON_P)
        E["gid"] = gid[E["row"]]
    # pulse-train events: each transit's strongest positive run of 1-3 CCDs (min z >= Z_EACH)
    pb, _ = run_events(zs, +1.0)
    pz = np.maximum(pb["single"][0], pb["flash"][0])
    pstart = np.where(pb["flash"][0] >= pb["single"][0], pb["flash"][2], pb["single"][2])
    p_rows = np.nonzero(pz > 0)[0]
    p_t = t_ccd[p_rows, np.maximum(pstart[p_rows], 0)]
    p_g = gid[p_rows]

    def per_star(E, i):
        m = E["gid"] == i
        return {k: v[m] for k, v in E.items()}

    gstart = np.r_[0, np.cumsum(np.bincount(gid, minlength=ng))[:-1]]
    gend = gstart + np.bincount(gid, minlength=ng)
    ev_sorted = {}
    for s_ in (1, -1):
        oo = np.argsort(ev[s_]["gid"], kind="stable")
        ev_sorted[s_] = ({k: v[oo] for k, v in ev[s_].items()}, np.searchsorted(ev[s_]["gid"][oo], np.arange(ng + 1)))
    po = np.argsort(p_g, kind="stable")
    p_t, p_g = p_t[po], p_g[po]
    p_idx = np.searchsorted(p_g, np.arange(ng + 1))

    vst_by_id = {int(r["source_id"]): r for r in vst}
    g_of = {int(s): i for i, s in enumerate(uniq)}
    ctrl = is_control(uniq)
    want = sorted(set(vst_by_id) | {int(x) for x, c in zip(uniq, ctrl) if c and int(x) not in vst_by_id})

    rows = []
    for s in want:
        r = vst_by_id.get(s)
        role = "vst" if r is not None else "control"
        row = {k: None for k in OUT_COLUMNS}
        row.update(source_id=s, role=role, candidate=False, candidate_type="")
        if r is not None:
            tau, amp, abbe, f = tau_min(r["variogram_char_timescales"]), _f(r["amplitude_estimate"]), \
                _f(r["mean_of_fov_abbe_values"]), _f(r["frequency"])
            al = is_alias(f)
            row.update(phot_g_mean_mag=_f(r["phot_g_mean_mag"]), bp_rp=_f(r["bp_rp"]), frequency=f, tau_min_d=tau,
                       amplitude_estimate=amp, abbe=abbe, score_cat=catalogue_score(tau, amp, abbe, al), alias=al,
                       excluded_class=excluded_class(r),
                       astrometry_ok=str(r.get("unreliable_astrometry") or "").strip().lower() == "false")
        i = g_of.get(s)
        if i is not None:
            a, b = gstart[i], gend[i]
            row["n_transits"] = int(n_tr[i])
            if role == "control":
                v = lc["af_flux"][a:b][ok[a:b]]
                med = float(np.median(v)) if len(v) else float("nan")
                row["phot_g_mean_mag"] = G_ZERO - 2.5 * math.log10(med) if med > 0 else None
            if n_tr[i] >= N_TRANSIT_MIN:
                row["noise_ccd"] = float(noise[i])
                for s_, pre in ((1, ""), (-1, "neg_")):
                    E, idx = ev_sorted[s_]
                    sl = slice(idx[i], idx[i + 1])
                    zz, clean = E["z"][sl], E["clean"][sl]
                    row[f"z_{pre}flash_raw"] = float(zz.max()) if len(zz) else 0.0
                    row[f"n_{pre}flash"] = int(len(zz))
                    row[f"n_{pre}flash_clean"] = int(clean.sum())
                    row[f"n_{pre}flash_rep"] = int((clean & (zz >= Z_REPEAT)).sum())
                    zc = np.where(clean, zz, 0.0)
                    row[f"z_{pre}flash"] = float(zc.max()) if len(zc) else 0.0
                    row[f"z_{pre}flash2"] = float(np.sort(zc)[-2]) if len(zc) >= 2 else 0.0   # 2nd transit
                    if s_ == 1 and len(zz):
                        jj = int(np.argmax(zc)) if zc.max() > 0 else int(np.argmax(zz))   # first maximum
                        j, L, k0 = int(E["row"][sl][jj]), int(E["len"][sl][jj]), int(E["start"][sl][jj])
                        row.update(flash_len=L, flash_ccd=k0 + 1, flash_amp=float(np.mean(e[j, k0:k0 + L])),
                                   flash_time=f"{t_ccd[j, k0]:.6f}", flash_edge=bool(k0 == 0 or k0 + L == N_AF),
                                   flash_flagged=bool(E["flagged"][sl][jj]), common_p=float(E["common_p"][sl][jj]))
                samples = t_ccd[a:b][np.isfinite(zs[a:b])]
                evt = p_t[p_idx[i]:p_idx[i + 1]]
                if role == "vst":
                    ff = row["frequency"]
                else:   # controls are folded at a fixed pseudo-frequency: the test's null distribution
                    ff = 1.0 + 70.0 * (((s * 2654435761) % 1000003) / 1000003.0)
                row["z_fold"], row["fold_freq"], row["fold_k"] = pulse_train(evt, samples, ff)
        decide(row)
        rows.append(row)
    if return_detail:
        return rows, {"z": z, "ok": ok, "gid": gid, "uniq": uniq, "lc": lc, "n_tr": n_tr, "ev": ev,
                      "t_ccd": t_ccd, "p0": p0}
    return rows


def in_sample(row: dict) -> bool:
    """A short-timescale source with per-CCD data, reliable astrometry and no excluded known class."""
    return (row["role"] == "vst" and row.get("z_flash") is not None and bool(row.get("astrometry_ok"))
            and not row.get("excluded_class"))


def decide(row: dict) -> None:
    """The pre-registered decision rule. The mirror (the same rule on dimming events) is counted in summary() as
    the empirical rate of instrument-made events."""
    if not in_sample(row):
        return
    if (row.get("z_flash2") or 0) >= Z_REPEAT:
        row["candidate"], row["candidate_type"] = True, "repeat"
    elif (row.get("z_flash") or 0) >= Z_SINGLE:
        row["candidate"], row["candidate_type"] = True, "flash"
    elif (row.get("z_fold") or 0) >= ZF_CUT and not row.get("alias"):
        row["candidate"], row["candidate_type"] = True, "pulse"


# ------------------------------------------------------------------ shard I/O

def interval(key: str, spec: dict | None, own_min: int) -> tuple[int, int]:
    """The shard's source_id interval for short-timescale rows: from the region's first id (first file) or this
    file's smallest id, to the next file's smallest id minus one (or the region's last id for the last file)."""
    p = dr4data.parse_key(key)
    lo = p["region_source_id_min"] if p["file"] == "001" else int(own_min)
    nxt = (spec or {}).get("next")
    if nxt:
        q = dr4data.parse_key(nxt)
        nmin, _nmax, _b = dr4data.file_source_id_range(q["url"])
        hi = int(nmin) - 1
    else:
        hi = p["region_source_id_max"]
    return lo, hi


def shard_spec(key: str):
    path = HERE / "shards.json"
    if path.exists():
        table = json.loads(path.read_text(encoding="utf-8"))
        if key in table:
            return table[key]
    raise KeyError(f"shard {key} is not in {path}")


def save_inputs(folder: Path, key: str, lc: dict, vst: list[dict], meta: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(folder / f"{key}.ccd.npz", **{c: lc[c] for c in dr4data.CCD_COLUMNS})
    with open(folder / f"{key}.vst.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=VST_COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(vst)
    (folder / f"{key}.meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


def load_inputs(folder: Path, key: str):
    with np.load(Path(folder) / f"{key}.ccd.npz") as d:
        lc = {c: d[c] for c in d.files}
    for c in ("ccd_acq_flags", "ccd_proc_flags", "phot_ccd_proc_flags"):   # as dr4data.list_to_2d gives them
        lc[c] = lc[c].astype(np.int32)
    with open(Path(folder) / f"{key}.vst.csv", newline="", encoding="utf-8") as f:
        vst = list(csv.DictReader(f))
    meta = json.loads((Path(folder) / f"{key}.meta.json").read_text(encoding="utf-8"))
    return lc, vst, meta


def fetch_shard(key: str, threads: int = 6):
    """Live inputs of one shard: (per-CCD rows, short-timescale rows, info)."""
    p = dr4data.parse_key(key)
    t0 = time.time()
    lc, info = dr4data.read_ccd_photometry(p["url"], threads=threads)
    info["ccd_seconds"] = round(time.time() - t0, 1)
    if not (p["region_source_id_min"] <= info["source_id_min"] <= info["source_id_max"] <= p["region_source_id_max"]):
        raise RuntimeError(f"file source_id range is outside its HEALPix region {p['region']}")
    try:
        spec = shard_spec(key)
    except KeyError:
        spec = None
        print(f"warning: {key} not in shards.json; treating it as the last file of its region", flush=True)
    lo, hi = interval(key, spec, info["source_id_min"])
    t1 = time.time()
    vst = dr4data.tap_query(vst_adql(lo, hi))
    info.update(tap_seconds=round(time.time() - t1, 1), vst_rows=len(vst), interval=[lo, hi])
    return lc, vst, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.ccd.npz, .vst.csv and .meta.json saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=6, help="parallel HTTP range requests to the CDN")
    ap.add_argument("--calibration", action="store_true",
                    help="calibration phase: same output file, but no candidates are listed in the shard answer")
    a = ap.parse_args(argv)
    t0 = time.time()
    info = {}
    if a.input:
        lc, vst, meta = load_inputs(Path(a.input), a.shard)
    else:
        lc, vst, info = fetch_shard(a.shard, a.threads)
        meta = {"interval": info["interval"], "file_rows": info["file_rows"]}
        if a.save_input:
            save_inputs(Path(a.save_input), a.shard, lc, vst, meta)
    rows = score_shard(lc, vst)
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="source_id")
    vmap = {int(r["source_id"]): r for r in vst}
    cands = sorted((r for r in rows if r["candidate"] and not a.calibration),
                   key=lambda r: (-(r["z_fold"] if r["candidate_type"] == "pulse" else r["z_flash"]), r["source_id"]))
    cands = [canonical.candidate(
        r["source_id"], r["z_fold"] if r["candidate_type"] == "pulse" else r["z_flash"],
        _f(vmap[r["source_id"]]["ra"]), _f(vmap[r["source_id"]]["dec"]), EPOCH, f"gaia_dr4:{r['source_id']}",
        candidate_type=r["candidate_type"], phot_g_mean_mag=r["phot_g_mean_mag"], bp_rp=r["bp_rp"],
        frequency=r["frequency"], score_cat=r["score_cat"], z_flash=r["z_flash"], flash_len=r["flash_len"],
        flash_ccd=r["flash_ccd"], flash_amp=r["flash_amp"], flash_time_tcb=r["flash_time"], flash_edge=r["flash_edge"], z_fold=r["z_fold"],
        fold_freq=r["fold_freq"], n_flash_clean=r["n_flash_clean"], n_flash_rep=r["n_flash_rep"], b=_f(vmap[r["source_id"]].get("b")))
        for r in cands]
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/{a.shard}.*)" if a.input else "")
    n_rows = int(len(lc["source_id"]))
    ans = canonical.shard_answer(path, n_rows, cands, release, runtime_s=time.time() - t0,
                                 packages=("numpy", "pyarrow"))
    ans["summary"] = summary(rows)
    Path(a.out, f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {len(vst)} short-timescale rows (interval {meta['interval']}), {n_rows} transit rows, "
          f"summary {json.dumps(ans['summary'])}, {len(cands)} candidates, digest {ans['digest']}, "
          f"{time.time() - t0:.1f} s")
    if info:
        print("fetch: " + json.dumps({k: v for k, v in info.items()}))
    return 0


def summary(rows: list[dict]) -> dict:
    """Named counts sent with the shard answer (and compared by cross-checks). The *_mirror counts apply the
    candidate rule to dimming events (sign flipped): the empirical rate of instrument-made events."""
    def cnt(pred):
        return sum(1 for r in rows if pred(r))
    ctl = lambda r: r["role"] == "control" and r["z_flash"] is not None   # noqa: E731
    return {
        "n_vst": cnt(lambda r: r["role"] == "vst"),
        "n_vst_in_file": cnt(lambda r: r["role"] == "vst" and r["n_transits"] is not None),
        "n_vst_scored": cnt(lambda r: r["role"] == "vst" and r["z_flash"] is not None),
        "n_vst_scored_astrometry_ok": cnt(lambda r: r["role"] == "vst" and r["z_flash"] is not None
                                          and bool(r["astrometry_ok"])),
        "n_sample": cnt(in_sample), "n_control": cnt(ctl),
        "n_sample_repeat": cnt(lambda r: in_sample(r) and r["z_flash2"] >= Z_REPEAT),
        "n_sample_repeat_mirror": cnt(lambda r: in_sample(r) and r["z_neg_flash2"] >= Z_REPEAT),
        "n_sample_single": cnt(lambda r: in_sample(r) and r["z_flash"] >= Z_SINGLE),
        "n_sample_single_mirror": cnt(lambda r: in_sample(r) and r["z_neg_flash"] >= Z_SINGLE),
        "n_sample_flash15": cnt(lambda r: in_sample(r) and r["z_flash"] >= Z_REPEAT),
        "n_sample_flash15_mirror": cnt(lambda r: in_sample(r) and r["z_neg_flash"] >= Z_REPEAT),
        "n_control_flash15": cnt(lambda r: ctl(r) and r["z_flash"] >= Z_REPEAT),
        "n_control_flash15_mirror": cnt(lambda r: ctl(r) and r["z_neg_flash"] >= Z_REPEAT),
        "n_control_repeat": cnt(lambda r: ctl(r) and r["z_flash2"] >= Z_REPEAT),
        "n_control_single": cnt(lambda r: ctl(r) and r["z_flash"] >= Z_SINGLE),
        "n_sample_pulse": cnt(lambda r: in_sample(r) and r["z_fold"] >= ZF_CUT and not r["alias"]),
        "n_control_pulse": cnt(lambda r: ctl(r) and r["z_fold"] >= ZF_CUT),
        "n_candidates": cnt(lambda r: r["candidate"]),
    }


if __name__ == "__main__":
    sys.exit(main())
