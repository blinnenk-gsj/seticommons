"""Aperiodic grey (achromatic) dips in ZTF g and r light curves (SETI Commons problem r3-art-multisurvey-achromatic-dips,
first survey: ZTF).

One shard is one ZTF field and CCD (key ztfFFFFFF-cCC; quadrant keys ztfFFFFFF-cCC-qQ where the CCD holds more than
1 GB): the g and r Parquet files of IRSA's bulk ZTF DR24 light curves (ztfdata.py). g and r objects are paired by
position and matched to the Gaia DR4 stars of the shard's sky circle that pass the pre-registered cuts
(sample_adql_circle). The pipeline looks for dips (runs of at least two consecutive low epochs, the two bands
merged in time order), then tests whether the best dip is grey: g and r epochs inside the dip are paired when
they are close in time, and the g and r depths must agree (depth ratio consistent with 1) while disagreeing with
interstellar dust (R_V = 3.1). It also checks whether other low epochs fold onto a period, whether other stars
of the shard were low in the same exposures, and whether the dip lasts longer than SPAN_MAX. The exact test is
in preregistration.md; the numbers there and here must agree.

Usage (from this folder):
    python search.py --shard ztf000626-c12               # live (IRSA bulk files + Gaia TAP), cached in ./cache
    python search.py --shard ztf000626-c12 --offline     # only from ./cache (same digest)
    python search.py --shard hpx6-28149 --source api     # debugging: one IRSA API call per star of a sky pixel
Writes out/<shard>.csv (canonical output, one row per scored star) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import ztfdata   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("ZTF DR24 bulk light curves (IRSA data/ZTF/lc/lc_dr24 Parquet, checked against checksum.md5) and "
                "Gaia DR4 gaiadr4.gaia_source / vari_eclipsing_binary via the ESA Gaia archive TAP service")
DATA_RELEASE_API = ("ZTF DR24 light curves (IRSA nph_light_curves, COLLECTION=ztf_dr24) and Gaia DR4 "
                    "gaiadr4.gaia_source / vari_eclipsing_binary via the ESA Gaia archive TAP service")
G_MIN, G_MAX = 12.5, 16.0     # sample: phot_g_mean_mag (ZTF saturates at about 12.5-13 mag)
RUWE_MAX = 1.4
IPD_MULTI_MAX = 2             # ipd_frac_multi_peak
DEC_MIN = -31.0               # stars further south have (almost) no ZTF data
OID_MIN = 20                  # good epochs an object (field/CCD-quadrant/filter) needs to be normalised
N_EPOCH_MIN = 300             # good g + r epochs needed to score a star
N_BAND_MIN = 50               # ... and at least this many in each band
Z_EACH = 3.0                  # every epoch of a dip is at least this many sigma low (in its own band)
GAP_MAX = 10.0                # days: consecutive low epochs further apart than this are separate dips
DEPTH_MIN = 0.01              # inverse-variance weighted mean fractional depth of a dip (both bands pooled)
Z_CUT = 12.0                  # dip statistic threshold (to be checked on scrambled light curves: calibrate.py)
SPAN_MAX = 60.0               # days: a run longer than this is a slow fade ("long"), not a dip
PAIR_FRAC = 0.25              # g and r epochs pair if |dt| <= max(PAIR_FRAC * dip span, PAIR_MIN)
PAIR_MIN = 0.125              # days (3 h; ZTF takes g and r a median 2 h apart on the same night)
K_DUST = 3.172 / 2.271        # A_g / A_r for R_V = 3.1 dust (Schlafly & Finkbeiner 2011, PS1 g and r, which
                              # ZTF g and r resemble): 1.397
GREY_NSIG = 2.0               # grey needs |d_g - d_r| <= GREY_NSIG sigma ...
DUST_NSIG = 3.0               # ... and the dust prediction exceeding d_g by more than DUST_NSIG sigma
COLOUR_NSIG = 3.0             # red / blue if d_g - d_r is beyond +- COLOUR_NSIG sigma
FOLD_PMIN = 0.2               # days: shortest trial period of the fold test
FOLD_HALF_MIN = 0.05          # days: minimum half-width of the in-phase window
COMMON_P = 1e-3               # a dip epoch shared by more low stars (same exposure) than Poisson allows at P <
                              # COMMON_P marks the dip as a common-epoch artefact
MAG_TO_FRAC = 0.4 * math.log(10)   # fractional flux error per magnitude error

SAMPLE_COLUMNS = ["source_id", "ra", "dec", "pmra", "pmdec", "phot_g_mean_mag", "bp_rp", "ruwe",
                  "phot_variable_best_class", "eb_source_id"]
OUT_COLUMNS = ["source_id", "phot_g_mean_mag", "bp_rp", "n_g", "n_r", "n_oid", "scatter_g", "scatter_r", "z_dip",
               "n_dip", "t_start_mjd", "span_d", "n_pair_g", "n_pair_r", "depth_g", "err_g", "depth_r", "err_r",
               "depth_ratio", "depth_ratio_err", "z_grey", "z_dust", "colour_class", "n_dips", "periodic",
               "period_d", "common_p", "n_common", "common_epoch", "long_dip", "known_var", "candidate", "oid_g",
               "oid_r"]


def sample_adql(lo: int, hi: int) -> str:
    """The pre-registered star list of one shard: Gaia DR4 sources in the pixel's source_id range."""
    return ("SELECT g.source_id, g.ra, g.dec, g.pmra, g.pmdec, g.phot_g_mean_mag, g.bp_rp, g.ruwe, "
            "g.phot_variable_best_class, eb.source_id AS eb_source_id "
            "FROM gaiadr4.gaia_source AS g "
            "LEFT OUTER JOIN gaiadr4.vari_eclipsing_binary AS eb ON eb.source_id = g.source_id "
            f"WHERE g.source_id BETWEEN {int(lo)} AND {int(hi)} "
            f"AND g.phot_g_mean_mag BETWEEN {G_MIN} AND {G_MAX} AND g.ruwe <= {RUWE_MAX} "
            f"AND g.ipd_frac_multi_peak <= {IPD_MULTI_MAX} AND g.dec >= {DEC_MIN} "
            "AND g.phot_bp_mean_mag IS NOT NULL AND g.phot_rp_mean_mag IS NOT NULL "
            "ORDER BY g.source_id")


def sample_adql_circle(ra: float, dec: float, radius: float) -> str:
    """The pre-registered star list of a bulk shard: the same cuts inside a circle (degrees) that covers every ZTF
    object of the shard (ztfdata.sky_circle; centre and radius rounded before they are written here)."""
    return ("SELECT g.source_id, g.ra, g.dec, g.pmra, g.pmdec, g.phot_g_mean_mag, g.bp_rp, g.ruwe, "
            "g.phot_variable_best_class, eb.source_id AS eb_source_id "
            "FROM gaiadr4.gaia_source AS g "
            "LEFT OUTER JOIN gaiadr4.vari_eclipsing_binary AS eb ON eb.source_id = g.source_id "
            f"WHERE 1 = CONTAINS(POINT('ICRS', g.ra, g.dec), CIRCLE('ICRS', {ra:.5f}, {dec:.5f}, {radius:.4f})) "
            f"AND g.phot_g_mean_mag BETWEEN {G_MIN} AND {G_MAX} AND g.ruwe <= {RUWE_MAX} "
            f"AND g.ipd_frac_multi_peak <= {IPD_MULTI_MAX} AND g.dec >= {DEC_MIN} "
            "AND g.phot_bp_mean_mag IS NOT NULL AND g.phot_rp_mean_mag IS NOT NULL "
            "ORDER BY g.source_id")


# ------------------------------------------------------------------ helpers

def _f(v):
    """A finite float or None (never NaN: the contract wants null for missing values)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _clean(v):
    if isinstance(v, (float, np.floating)):
        return _f(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    return v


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


def dust_depth_g(d_r):
    """g depth that R_V = 3.1 dust gives with r depth d_r: 1 - (1 - d_r)^K_DUST."""
    return 1.0 - np.power(np.clip(1.0 - np.asarray(d_r, dtype=float), 1e-9, None), K_DUST)


# ------------------------------------------------------------------ light curves

def make_curve(t, band, oid, expid, mag, magerr, catflags) -> dict | None:
    """Good epochs of one star as {t, band, oid, expid, flux, ferr}, sorted by (t, band, oid); None if none is left.

    Good epoch: catflags == 0, finite time and mag, finite magerr > 0. Objects (one ZTF object per field, CCD
    quadrant and filter) with fewer than OID_MIN good epochs are dropped. flux is relative to the object's median
    magnitude, 10^(-0.4 (mag - median mag)); ferr = 0.921 magerr flux."""
    t, band, oid, expid = (np.asarray(x) for x in (t, band, oid, expid))
    mag, magerr, catflags = (np.asarray(x) for x in (mag, magerr, catflags))
    good = (catflags == 0) & np.isfinite(t) & np.isfinite(mag) & np.isfinite(magerr) & (magerr > 0)
    for o in np.unique(oid[good]):
        m = good & (oid == o)
        if m.sum() < OID_MIN:
            good &= ~m
    if not good.any():
        return None
    t, band, oid, expid = t[good].astype(float), band[good].astype(np.int64), oid[good].astype(np.int64),         expid[good].astype(np.int64)
    mag, magerr = mag[good].astype(float), magerr[good].astype(float)
    flux = np.empty(len(t))
    for o in np.unique(oid):
        m = oid == o
        flux[m] = 10 ** (-0.4 * (mag[m] - np.median(mag[m])))
    ferr = MAG_TO_FRAC * magerr * flux
    order = np.lexsort((oid, band, t))
    return {"t": t[order], "band": band[order], "oid": oid[order], "expid": expid[order], "flux": flux[order],
            "ferr": ferr[order]}


def clean_curve(lc: dict, ra: float, dec: float) -> tuple[dict | None, int]:
    """API path: good epochs of one star from a parsed API answer (make_curve), using the objects whose median
    position is within MATCH_ARCSEC of (ra, dec); and the number of raw rows of those objects."""
    if len(lc["oid"]) == 0:
        return None, 0
    keep = np.zeros(len(lc["oid"]), dtype=bool)
    cosd = math.cos(math.radians(dec))
    for o in np.unique(lc["oid"]):
        m = lc["oid"] == o
        r0, d0 = float(np.nanmedian(lc["ra"][m])), float(np.nanmedian(lc["dec"][m]))
        dra = ((r0 - ra + 180.0) % 360.0 - 180.0) * cosd
        if math.hypot(dra, d0 - dec) * 3600.0 <= ztfdata.MATCH_ARCSEC:
            keep |= m
    keep &= np.isin(lc["filtercode"], ["zg", "zr"])
    n_raw = int(keep.sum())
    if not keep.any():
        return None, n_raw
    band = (lc["filtercode"][keep] == "zr").astype(np.int64)        # 0 = g, 1 = r
    return make_curve(lc["mjd"][keep], band, lc["oid"][keep], lc["expid"][keep], lc["mag"][keep],
                      lc["magerr"][keep], lc["catflags"][keep]), n_raw


def noise_model(flux: np.ndarray, ferr: np.ndarray, oid: np.ndarray):
    """Fractional depth d = 1 - F / median(F) and its sigma, per object (field/CCD-quadrant/filter):
    sigma^2 = (ferr / median)^2 + s_x^2, with s_x the object's robust scatter in excess of its errors."""
    d, s = np.empty(len(flux)), np.empty(len(flux))
    for o in np.unique(oid):
        m = oid == o
        med = float(np.median(flux[m]))
        dd = 1.0 - flux[m] / med
        e2 = (ferr[m] / med) ** 2
        s_tot = 1.4826 * float(np.median(np.abs(dd - np.median(dd))))
        s_x2 = max(0.0, s_tot * s_tot - float(np.median(e2)))
        d[m], s[m] = dd, np.sqrt(e2 + s_x2)
    return d, s


def find_runs(t: np.ndarray, z: np.ndarray) -> list[tuple[int, int]]:
    """Runs [a, b) of consecutive epochs (both bands, time order) with z >= Z_EACH and gaps <= GAP_MAX."""
    low = z >= Z_EACH
    runs, a = [], None
    for i in range(len(t)):
        if low[i] and a is not None and t[i] - t[i - 1] <= GAP_MAX:
            continue
        if a is not None:
            runs.append((a, i))
            a = None
        if low[i]:
            a = i
    if a is not None:
        runs.append((a, len(t)))
    return runs


def _wmean(d: np.ndarray, s: np.ndarray) -> tuple[float, float]:
    w = 1.0 / s ** 2
    return float(np.sum(w * d) / np.sum(w)), float(1.0 / math.sqrt(np.sum(w)))


def colour_test(t, band, d, s, in_run) -> dict:
    """The pre-registered greyness test of one dip for non-simultaneous g and r epochs.

    Pairing window W = max(PAIR_FRAC * span, PAIR_MIN). A g epoch of the dip is used if an r epoch of the dip is
    within W of it, and vice versa. d_g, d_r: inverse-variance weighted depths of the paired epochs.
    z_grey = (d_g - d_r) / hypot(s_g, s_r); z_dust = (dust_depth_g(d_r) - d_g) / hypot(s_g, f'(d_r) s_r).
    Class, in this order: single_band (the dip has epochs in one band only), unpaired (both bands, but no g-r pair
    within W), red (z_grey > COLOUR_NSIG), blue (z_grey < -COLOUR_NSIG),
    grey (|z_grey| <= GREY_NSIG and z_dust > DUST_NSIG), otherwise untestable."""
    out = {"n_pair_g": 0, "n_pair_r": 0, "depth_g": None, "err_g": None, "depth_r": None, "err_r": None,
           "depth_ratio": None, "depth_ratio_err": None, "z_grey": None, "z_dust": None, "colour_class": "unpaired"}
    idx = np.nonzero(in_run)[0]
    tr = t[idx]
    span = float(tr[-1] - tr[0]) if len(tr) else 0.0
    W = max(PAIR_FRAC * span, PAIR_MIN)
    gi, ri = idx[band[idx] == 0], idx[band[idx] == 1]
    if len(gi) == 0 or len(ri) == 0:
        out["colour_class"] = "single_band"
        return out
    close = np.abs(t[gi][:, None] - t[ri][None, :]) <= W
    pg, pr = gi[close.any(1)], ri[close.any(0)]
    out["n_pair_g"], out["n_pair_r"] = int(len(pg)), int(len(pr))
    if len(pg) == 0:
        return out
    dg, sg = _wmean(d[pg], s[pg])
    dr, sr = _wmean(d[pr], s[pr])
    sD = math.hypot(sg, sr)
    zg = (dg - dr) / sD
    k = K_DUST * max(1.0 - dr, 1e-9) ** (K_DUST - 1.0)            # d(dust_depth_g)/d(d_r)
    zd = (float(dust_depth_g(dr)) - dg) / math.hypot(sg, k * sr)
    if zg > COLOUR_NSIG:
        cls = "red"
    elif zg < -COLOUR_NSIG:
        cls = "blue"
    elif abs(zg) <= GREY_NSIG and zd > DUST_NSIG:
        cls = "grey"
    else:
        cls = "untestable"
    ratio = dg / dr if dr > 0 else None
    rerr = abs(ratio) * math.hypot(sg / dg, sr / dr) if ratio is not None and dg != 0 else None
    out.update(depth_g=dg, err_g=sg, depth_r=dr, err_r=sr, depth_ratio=ratio, depth_ratio_err=rerr, z_grey=zg,
               z_dust=zd, colour_class=cls)
    return out


def fold_periodic(t, z, in_run, span, t_mid) -> tuple[bool, float | None]:
    """Fold test: is there a trial period (FOLD_PMIN to the baseline) at which at least two low epochs (z >= Z_EACH)
    from at least two other cycles fall within max(span/2, FOLD_HALF_MIN) of a repeat of the dip, and at least
    half of all in-phase epochs outside the dip are low? Returns (periodic, the first trial period found to fold,
    in days; with ZTF's nightly sampling it can be a multiple of the true period)."""
    out_t, out_low = t[~in_run], z[~in_run] >= Z_EACH
    lt = out_t[out_low] - t_mid
    if len(lt) < 2:
        return False, None
    T = float(t[-1] - t[0])
    half = max(span / 2.0, FOLD_HALF_MIN)
    fmin, fmax = 1.0 / max(T, 2 * FOLD_PMIN), 1.0 / FOLD_PMIN
    step = 1.0 + half / (2.0 * max(T, 1.0))            # phase drift over the baseline <= half the window
    nf = int(math.log(fmax / fmin) / math.log(step)) + 1
    freqs = fmin * step ** np.arange(nf)
    at = out_t - t_mid
    hits = []
    for c in range(0, nf, 8192):                       # pass 1: only the low epochs (cheap)
        f = freqs[c:c + 8192][:, None]
        ph = lt[None, :] * f
        cyc = np.rint(ph)
        inph = (np.abs(ph - cyc) <= half * f) & (cyc != 0)
        cnt = inph.sum(1)
        cmin = np.where(inph, cyc, np.inf).min(1)
        cmax = np.where(inph, cyc, -np.inf).max(1)
        ok = (cnt >= 2) & (cmax > cmin)
        hits.extend((c + np.nonzero(ok)[0]).tolist())
    if not hits:
        return False, None
    hits = np.array(hits)
    for c in range(0, len(hits), 2048):                # pass 2: all epochs outside the dip, for the candidates
        f = freqs[hits[c:c + 2048]][:, None]
        ph = at[None, :] * f
        cyc = np.rint(ph)
        inph = (np.abs(ph - cyc) <= half * f) & (cyc != 0)
        nin = inph.sum(1)
        nlow = (inph & out_low[None, :]).sum(1)
        ok = 2 * nlow >= nin
        if ok.any():
            i = int(np.nonzero(ok)[0][0])              # lowest passing frequency of the first chunk with any
            return True, float(1.0 / f[i, 0])
    return False, None


def analyse_star(curve: dict, with_fold: bool = True) -> dict | None:
    """Score one star's cleaned light curve (clean_curve output). None if it has too few good epochs."""
    t, band = curve["t"], curve["band"]
    n_g, n_r = int((band == 0).sum()), int((band == 1).sum())
    if n_g + n_r < N_EPOCH_MIN or n_g < N_BAND_MIN or n_r < N_BAND_MIN:
        return None
    d, s = noise_model(curve["flux"], curve["ferr"], curve["oid"])
    z = d / s
    out = {"n_g": n_g, "n_r": n_r, "n_oid": int(len(np.unique(curve["oid"]))),
           "scatter_g": float(np.median(s[band == 0])), "scatter_r": float(np.median(s[band == 1])),
           "z_dip": None, "n_dip": None, "t_start_mjd": None, "span_d": None, "n_dips": 0, "periodic": None,
           "period_d": None, "long_dip": None, "z": z, "run_idx": None}
    out.update({k: None for k in ("n_pair_g", "n_pair_r", "depth_g", "err_g", "depth_r", "err_r", "depth_ratio",
                                  "depth_ratio_err", "z_grey", "z_dust")})
    out["colour_class"] = "none"
    best, zbest = None, 0.0
    for a, b in find_runs(t, z):
        n = b - a
        if n < 2:
            continue
        dep, _ = _wmean(d[a:b], s[a:b])
        if dep < DEPTH_MIN:
            continue
        out["n_dips"] += 1
        Z = float(np.sum(z[a:b]) / math.sqrt(n))
        if Z > zbest:
            best, zbest = (a, b), Z
    if best is None:
        return out
    a, b = best
    in_run = np.zeros(len(t), dtype=bool)
    in_run[a:b] = True
    span = float(t[b - 1] - t[a])
    out.update(z_dip=zbest, n_dip=b - a, t_start_mjd=float(t[a]), span_d=span, long_dip=bool(span > SPAN_MAX),
               run_idx=(a, b))
    out.update(colour_test(t, band, d, s, in_run))
    if with_fold and zbest >= Z_CUT:
        per, p = fold_periodic(t, z, in_run, span, 0.5 * (t[a] + t[b - 1]))
        out["periodic"], out["period_d"] = bool(per), p
    return out


def is_candidate(r: dict) -> bool:
    """Catalogued variables are not excluded (known_var is only a flag for the vetters)."""
    return bool(r["z_dip"] is not None and r["z_dip"] >= Z_CUT and r["colour_class"] == "grey"
                and r["periodic"] is False and r.get("common_epoch") is False and r["long_dip"] is False)


class ExposureContext:
    """Which other stars of the shard were low in the same ZTF exposure (expid): a dip that many stars share is a
    cloud, a bad calibration or a detector effect, not a property of one star."""

    def __init__(self, curves: dict, zs: dict):
        sids = sorted(zs)
        E = np.concatenate([curves[s]["expid"] for s in sids]) if sids else np.zeros(0, np.int64)
        L = np.concatenate([zs[s] >= Z_EACH for s in sids]) if sids else np.zeros(0, bool)
        S = np.concatenate([np.full(len(zs[s]), s, dtype=np.int64) for s in sids]) if sids else np.zeros(0, np.int64)
        o = np.lexsort((S, E))
        self.E, self.low, self.S = E[o], L[o], S[o]
        self.p0 = float(self.low.mean()) if len(L) else 0.0

    def epoch_p(self, expids, sid: int) -> np.ndarray:
        """Per dip epoch: Poisson probability of at least the observed number of other stars low in that exposure."""
        out = np.ones(len(expids))
        for i, x in enumerate(expids):
            a, b = np.searchsorted(self.E, x), np.searchsorted(self.E, x, side="right")
            other = self.S[a:b] != sid
            n_obs, n_low = int(other.sum()), int((other & self.low[a:b]).sum())
            out[i] = poisson_sf(n_low, self.p0 * n_obs)
        return out

    def judge(self, r: dict, curve: dict, sid: int) -> None:
        """Adds common_p (smallest per-epoch probability), n_common (dip epochs in exposures where other stars are
        low, P < COMMON_P) and common_epoch (at least half of the dip's epochs are such) to a scored row whose dip
        reaches Z_CUT (None otherwise). One bad exposure inside a long dip does not reject the dip."""
        if r.get("z_dip") is None or r["z_dip"] < Z_CUT:
            r["common_p"], r["n_common"], r["common_epoch"] = None, None, None
            return
        a, b = r["run_idx"]
        p = self.epoch_p(curve["expid"][a:b], sid)
        n_flag = int((p < COMMON_P).sum())
        r["common_p"], r["n_common"], r["common_epoch"] = float(p.min()), n_flag, bool(2 * n_flag >= len(p))


def known_variable(star: dict) -> bool:
    return bool(str(star.get("phot_variable_best_class") or "").strip()) or bool(
        str(star.get("eb_source_id") or "").strip())


def score_curves(curves: dict, stars: dict, with_fold: bool = True, return_context: bool = False):
    """One output row per star with enough good epochs. curves: {source_id: clean_curve dict};
    stars: {source_id: sample row}."""
    rows, zs = [], {}
    for sid in sorted(curves):
        r = analyse_star(curves[sid], with_fold)
        if r is None:
            continue
        zs[sid] = r.pop("z")
        s = stars.get(sid, {})
        rows.append({"source_id": sid, "phot_g_mean_mag": _f(s.get("phot_g_mean_mag")), "bp_rp": _f(s.get("bp_rp")),
                     **r, "known_var": known_variable(s)})
    ctx = ExposureContext(curves, zs)
    for r in rows:
        ctx.judge(r, curves[r["source_id"]], r["source_id"])
        r["candidate"] = is_candidate(r)
    return (rows, ctx) if return_context else rows


def output_rows(rows: list[dict]) -> list[dict]:
    """Rows for the canonical file: only OUT_COLUMNS, NaN and infinities as null."""
    return [{c: _clean(r.get(c)) for c in OUT_COLUMNS} for r in rows]


def rank_candidates(rows: list[dict]) -> list[dict]:
    """Candidates by score (z_dip) highest first, ties by source_id (SHARD_CONTRACT)."""
    return sorted((r for r in rows if r["candidate"]), key=lambda r: (-r["z_dip"], int(r["source_id"])))


# ------------------------------------------------------------------ shard I/O

def _cached_sample(p: Path | None, offline: bool, query) -> list[dict]:
    if p is not None and p.exists():
        with open(p, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    if offline:
        raise FileNotFoundError(f"no cached sample at {p}")
    rows = [{c: r.get(c, "") for c in SAMPLE_COLUMNS} for r in ztfdata.tap_query(query())]
    if p is not None:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=SAMPLE_COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    return rows


def load_sample(key: str, cache: Path | None, offline: bool) -> list[dict]:
    """Sample of a sky-pixel key (hpx6-N, API path)."""
    spec = ztfdata.parse_key(key)
    return _cached_sample(Path(cache) / f"{key}.sample.csv" if cache else None, offline,
                          lambda: sample_adql(spec["source_id_min"], spec["source_id_max"]))


def query_positions(sample: list[dict]) -> list[dict]:
    out = []
    for s in sample:
        ra, dec = ztfdata.propagate(float(s["ra"]), float(s["dec"]), _f(s.get("pmra")), _f(s.get("pmdec")))
        out.append({**s, "query_ra": ra, "query_dec": dec})
    return out


def build_curves(sample: list[dict], raw: dict[int, str]) -> tuple[dict, int]:
    """API path: {source_id: curve} and the number of raw rows of the matched objects."""
    curves, n_rows = {}, 0
    for s in sample:
        sid = int(s["source_id"])
        c, n = clean_curve(ztfdata.parse_lc(raw[sid]), float(s["query_ra"]), float(s["query_dec"]))
        n_rows += n
        if c is not None:
            curves[sid] = c
    return curves, n_rows


def bulk_curves(objs: dict, lcs: dict, matched: dict[int, dict]) -> tuple[dict, int, dict]:
    """Bulk path: {source_id: curve} for the Gaia stars matched to ZTF sources, the number of epochs of their
    objects (n_input_rows), and {source_id: {oid_g, oid_r}}. Exposure ids come from the epoch times of all
    objects read for the shard (ztfdata.exposure_ids)."""
    band_of = dict(zip(objs["objectid"].tolist(), objs["band"].tolist()))
    times = {0: [], 1: []}
    for o, (t, *_r) in lcs.items():
        times[band_of[o]].append(t)
    expo = ztfdata.exposure_ids({b: np.concatenate(v) if v else np.zeros(0) for b, v in times.items()})
    curves, meta, n_rows = {}, {}, 0
    for sid in sorted(matched):
        src = matched[sid]
        parts = []
        for o in (src["oid_g"], src["oid_r"]):
            if o is None or o not in lcs:
                continue
            t, mag, merr, cf = lcs[o]
            b = band_of[o]
            u, ids = expo[b]
            e = ids[np.searchsorted(u, t)] if len(t) else np.zeros(0, dtype=np.int64)
            parts.append((t, np.full(len(t), b), np.full(len(t), o), e, mag, merr, cf))
            n_rows += len(t)
        meta[sid] = {"oid_g": src["oid_g"], "oid_r": src["oid_r"]}
        if not parts:
            continue
        c = make_curve(*(np.concatenate([p[i] for p in parts]) for i in range(7)))
        if c is not None:
            curves[sid] = c
    return curves, n_rows, meta


def load_bulk(key: str, cache: Path, offline: bool = False, threads: int = 6):
    """(curves, sample, n_input_rows, meta) of a bulk shard: fetch its files, read the objects, query the Gaia
    sample for the circle that covers them, pair g and r objects and match them to the sample."""
    paths = ztfdata.fetch_shard_files(key, cache, offline, threads)
    objs = ztfdata.read_objects(paths, N_BAND_MIN)
    if len(objs["objectid"]) == 0:
        return {}, [], 0, {}
    circle = ztfdata.sky_circle(objs["ra"], objs["dec"])
    sample = query_positions(_cached_sample(Path(cache) / f"{key}.sample.csv", offline,
                                            lambda: sample_adql_circle(*circle)))
    matched = ztfdata.match_gaia(ztfdata.pair_gr(objs), sample)
    wanted = [o for m in matched.values() for o in (m["oid_g"], m["oid_r"]) if o is not None]
    lcs = ztfdata.read_light_curves(paths, wanted)
    curves, n_rows, meta = bulk_curves(objs, lcs, matched)
    return curves, sample, n_rows, meta


def run_shard(key: str, cache: Path | None = Path("cache"), offline: bool = False, threads: int = 6,
              source: str = "bulk"):
    """(rows, sample, n_input_rows, curves) for one shard."""
    if source == "api":
        sample = query_positions(load_sample(key, cache, offline))
        raw = ztfdata.fetch_many(sample, cache, offline, threads)
        curves, n_rows = build_curves(sample, raw)
        meta = {}
    else:
        curves, sample, n_rows, meta = load_bulk(key, Path(cache), offline, threads)
    rows = score_curves(curves, {int(s["source_id"]): s for s in sample})
    for r in rows:
        r.update(meta.get(r["source_id"], {}))
    return rows, sample, n_rows, curves


def load_curves(key: str, cache: Path, offline: bool = True, source: str | None = None) -> tuple[dict, dict]:
    """({source_id: curve}, {source_id: sample row}) of a shard, for calibrate.py and completeness.py."""
    source = source or ("api" if key.startswith("hpx6-") else "bulk")
    if source == "api":
        sample = query_positions(load_sample(key, cache, offline))
        curves, _ = build_curves(sample, ztfdata.fetch_many(sample, cache, offline, progress=False))
    else:
        curves, sample, _, _ = load_bulk(key, Path(cache), offline)
    return curves, {int(s["source_id"]): s for s in sample}


def deduplicate(shard_rows: dict[str, list[dict]]) -> list[dict]:
    """Pre-registered de-duplication for the write-up (ZTF fields overlap, so a Gaia star can be scored in several
    shards): each source_id keeps the row of the shard where it has the most good epochs (n_g + n_r); ties go to
    the shard key that sorts first. Rows can be dicts from score_curves or from the canonical CSVs (strings).
    Returns the kept rows with a 'shard' field, sorted by source_id."""
    best: dict[int, tuple] = {}
    for key in sorted(shard_rows):
        for r in shard_rows[key]:
            sid = int(r["source_id"])
            n = int(float(r["n_g"])) + int(float(r["n_r"]))
            if sid not in best or n > best[sid][0]:
                best[sid] = (n, key, r)
    return [{**r, "shard": key} for sid, (n, key, r) in sorted(best.items())]


def write_outputs(key: str, rows: list[dict], sample: list[dict], n_rows: int, out: Path, release: str,
                  runtime_s: float | None = None) -> dict:
    path = Path(out) / f"{key}.csv"
    canonical.write_canonical(path, output_rows(rows), OUT_COLUMNS, id_key="source_id")
    stars = {int(s["source_id"]): s for s in sample}
    cands = []
    for r in rank_candidates(rows):
        s = stars.get(r["source_id"], {})
        t_end = r["t_start_mjd"] + r["span_d"]
        cands.append({k: _clean(v) for k, v in canonical.candidate(
            r["source_id"], r["z_dip"], _f(s.get("ra")), _f(s.get("dec")), ztfdata.GAIA_EPOCH,
            f"gaia_dr4:{r['source_id']}", phot_g_mean_mag=r["phot_g_mean_mag"], t_start_mjd=r["t_start_mjd"],
            t_end_mjd=t_end, span_d=r["span_d"], n_dip=r["n_dip"], n_dips=r["n_dips"], depth_g=r["depth_g"],
            depth_r=r["depth_r"], depth_ratio=r["depth_ratio"], depth_ratio_err=r["depth_ratio_err"],
            z_grey=r["z_grey"], z_dust=r["z_dust"], n_pair_g=r["n_pair_g"], n_pair_r=r["n_pair_r"],
            known_var=r["known_var"], oid_g=r.get("oid_g"), oid_r=r.get("oid_r"), survey="ztf").items()})
    ans = canonical.shard_answer(path, n_rows, cands, release, runtime_s=runtime_s, packages=("numpy", "pyarrow"))
    (Path(out) / f"{key}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    return ans


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--cache", default="cache", help="input cache folder (sample CSV and raw ZTF answers)")
    ap.add_argument("--offline", action="store_true", help="use only the cache; fail if an input is missing")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=6,
                    help="most connections open to IRSA at once (files and range pieces; keep small)")
    ap.add_argument("--source", choices=("bulk", "api"), default="bulk",
                    help="bulk: IRSA DR24 Parquet files (the search); api: one API call per star (debugging, "
                         "hpx6-N keys)")
    a = ap.parse_args(argv)
    if a.source == "bulk":
        ztfdata.parse_bulk_key(a.shard)
    t0 = time.time()
    rows, sample, n_rows, _ = run_shard(a.shard, Path(a.cache), a.offline, a.threads, a.source)
    release = DATA_RELEASE if a.source == "bulk" else DATA_RELEASE_API
    ans = write_outputs(a.shard, rows, sample, n_rows, Path(a.out), release, time.time() - t0)
    counts = {}
    for r in rows:
        if r["z_dip"] is not None and r["z_dip"] >= Z_CUT:
            counts[r["colour_class"]] = counts.get(r["colour_class"], 0) + 1
    print(f"{a.shard}: {len(sample)} sample stars, {n_rows} ZTF epochs, {len(rows)} scored, "
          f"{sum(r['z_dip'] is not None for r in rows)} with an eligible dip, "
          f"{sum(counts.values())} above Z_CUT {counts}, {ans['n_candidates']} candidates, "
          f"digest {ans['digest']}, {time.time() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
