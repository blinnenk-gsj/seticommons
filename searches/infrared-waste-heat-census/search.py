"""Infrared waste-heat census of the Gaia DR4 stars within 300 pc (SETI Commons campaign "Whose glow is it?").

One shard is one nested HEALPix level-4 pixel of the Gaia source_id (key hpx4-<pixel>, 3072 shards, about 1700
stars each). For every Gaia DR4 star of the pixel within 300 pc with reliable astrometry, the pipeline

1. matches AllWISE (W1-W4) and 2MASS (Ks) at their own epochs, after propagating the Gaia position with its
   proper motion;
2. predicts the stellar photosphere in W1-W4 from 2MASS Ks and an empirical main-sequence colour locus in
   Gaia BP-RP (locus.py, measured on 96 calibration shards by calibrate.py);
3. computes, for re-emission temperatures of 150, 300 and 600 K, gamma_95: the largest fraction of the star's
   light that a swarm could intercept and re-radiate without pushing any WISE band more than 2 sigma above the
   photosphere (the guaranteed per-star upper limit), and gamma_det: the smallest fraction that would make the
   star a clean excess candidate (the per-star completeness used for the population limit);
4. flags a significant excess (chi >= 5 in W3 or W4) and assigns it to the first matching class of the
   pre-registered ladder: artefact, extended, blend, nebular, young, confused (so faint that unrelated
   background sources this bright are common), clean. Only "clean" excesses are
   candidates; every candidate goes to one independent vetter. Nothing is called artificial.

The exact test and thresholds are in preregistration.md; the numbers there and here must agree.

Usage (from this folder):
    python search.py --shard hpx4-1000                       # live: Gaia DR4 TAP + IRSA TAP
    python search.py --shard hpx4-1000 --save-input cache    # also keep the inputs (about 0.5 MB)
    python search.py --shard hpx4-1000 --input cache         # offline, from the saved inputs
Writes out/<shard>.csv (canonical output, one row per sample star) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import fetch      # noqa: E402
import irdata     # noqa: E402
import locus      # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("Gaia DR4 gaia_source (ESA Gaia archive TAP); AllWISE allwise_p3as_psd, 2MASS fp_psc and Gaia DR3 "
                "gaia_dr3_source (IRSA TAP)")
EPOCH = irdata.EPOCH_GAIA
BPRP_MIN, BPRP_MAX = -0.10, 4.00     # colour range of the photosphere locus
DM_MS_LO, DM_MS_HI = -1.5, 1.5       # main sequence: M_G within this many mag of the ridge (positive = brighter)
TMASS_MATCH = 1.5                    # arcsec: 2MASS match radius at the source's own 2MASS epoch
KS_QUAL = ("A", "B")                 # 2MASS Ks anchor: ph_qual A or B (S/N > 7), cc_flg 0, rd_flg 1 or 2
WISE_SEP_MAX = 1.5                   # arcsec: an AllWISE centroid further than this from the star marks a blend
SAT_MAG = {"w1": 8.0, "w2": 7.0, "w3": 3.8, "w4": -0.4}   # brighter than this: band not used (saturation)
F0 = {"w1": 309.540, "w2": 171.787, "w3": 31.674, "w4": 8.363}   # Jy, zero points for constant F_nu
FLOOR = {"w1": 0.03, "w2": 0.03, "w3": 0.05, "w4": 0.05}  # minimum photosphere-model sigma (fraction of photosphere)
CHI_EXCESS = 5.0                     # excess significance threshold
SNR_EXCESS = {"w3": 5.0, "w4": 10.0}   # the excess band must itself be detected at this S/N
EXCESS_BANDS = ("w3", "w4")         # W2 is used in the limits only: at 150-600 K it is 8x less sensitive than W3
NSIG_LIMIT = 2.0                     # gamma_95: no band more than 2 sigma above the photosphere
RCHI2_MAX = 3.0                      # AllWISE profile-fit reduced chi^2 above this in an excess band: extended
NEB_RATIO = 2.0                      # sky noise of the band above this times the shard median: nebular
NEIGH_BEAM = {"w1": 6.5, "w2": 6.5, "w3": 6.5, "w4": 12.0}   # arcsec: Gaia neighbours inside this blend a band
NEIGH_DMAG = fetch.NEIGH_DMAG        # neighbours up to 4 mag fainter in G than the star count
BLEND_R = {"w3": 3.25, "w4": 6.0}   # arcsec: an unrelated source closer than this is not resolved (half the FWHM)
BG_MAX = 1e-3                        # confused: unrelated AllWISE sources as bright as the excess are expected
                                     # within BLEND_R of at least 1 star in 1000
TEMPS = (150, 300, 600)              # K
# Jy per (W m^-2) of bolometric flux that a blackbody of temperature T adds to each band (bandfactors.py, from the
# per-photon relative spectral responses of Wright et al. 2010 and the constant-F_nu zero points above).
BAND_K = {
    "w1": (1.539930e+05, 5.933154e+09, 3.623311e+11),
    "w2": (7.232742e+07, 9.130139e+10, 9.529948e+11),
    "w3": (9.898238e+11, 2.681340e+12, 1.530020e+12),
    "w4": (5.281258e+12, 3.234708e+12, 8.063640e+11),
}
FBOL0 = 2.518021002e-8               # W m^-2 for apparent bolometric magnitude 0 (IAU 2015 Resolution B2)
BANDS = ("w1", "w2", "w3", "w4")
LN10_4 = 0.4 * math.log(10.0)

# Mean dwarf sequence (Pecaut & Mamajek 2013, ApJS 208, 9; table version 2022.04.16 by E. Mamajek):
# spectral type, Gaia DR2 BP-RP, M_G, M_bol, M_Ks, Teff. Used for the main-sequence ridge (M_G) and the bolometric
# correction BC_Ks = M_bol - M_Ks, both interpolated linearly in BP-RP.
DWARF_SEQUENCE = (
    ("B9V", -0.120, 0.52, 0.08, 0.621, 10700), ("B9.5V", -0.087, 0.61, 0.24, 0.648, 10400),
    ("A0V", -0.037, 1.00, 0.78, 0.949, 9700), ("A1V", 0.005, 1.16, 1.02, 1.070, 9300),
    ("A2V", 0.068, 1.34, 1.28, 1.172, 8800), ("A3V", 0.110, 1.69, 1.66, 1.447, 8600),
    ("A4V", 0.166, 1.92, 1.92, 1.587, 8250), ("A5V", 0.194, 1.98, 2.01, 1.607, 8100),
    ("A6V", 0.222, 2.09, 2.13, 1.655, 7910), ("A7V", 0.263, 2.19, 2.24, 1.702, 7760),
    ("A8V", 0.320, 2.27, 2.34, 1.694, 7590), ("A9V", 0.327, 2.37, 2.45, 1.756, 7400),
    ("F0V", 0.377, 2.51, 2.58, 1.836, 7220), ("F1V", 0.434, 2.69, 2.77, 1.941, 7020),
    ("F2V", 0.490, 2.89, 2.97, 2.045, 6820), ("F3V", 0.518, 2.99, 3.07, 2.116, 6750),
    ("F4V", 0.546, 3.10, 3.19, 2.188, 6670), ("F5V", 0.587, 3.26, 3.35, 2.291, 6550),
    ("F6V", 0.640, 3.56, 3.66, 2.500, 6350), ("F7V", 0.670, 3.66, 3.77, 2.579, 6280),
    ("F8V", 0.694, 3.90, 4.01, 2.760, 6180), ("F9V", 0.719, 4.11, 4.20, 2.915, 6050),
    ("F9.5V", 0.767, 4.20, 4.29, 2.947, 5990), ("G0V", 0.784, 4.33, 4.42, 3.043, 5930),
    ("G1V", 0.803, 4.46, 4.55, 3.120, 5860), ("G2V", 0.823, 4.63, 4.72, 3.236, 5770),
    ("G3V", 0.832, 4.70, 4.78, 3.282, 5720), ("G4V", 0.841, 4.76, 4.83, 3.319, 5680),
    ("G5V", 0.850, 4.80, 4.88, 3.345, 5660), ("G6V", 0.869, 4.91, 4.99, 3.409, 5600),
    ("G7V", 0.880, 5.01, 5.08, 3.495, 5550), ("G8V", 0.900, 5.10, 5.16, 3.532, 5480),
    ("G9V", 0.950, 5.34, 5.39, 3.693, 5380), ("K0V", 0.983, 5.55, 5.59, 3.827, 5270),
    ("K1V", 1.010, 5.65, 5.72, 3.889, 5170), ("K2V", 1.100, 5.83, 5.81, 3.938, 5100),
    ("K3V", 1.210, 6.20, 6.13, 4.100, 4830), ("K4V", 1.340, 6.53, 6.46, 4.247, 4600),
    ("K5V", 1.430, 6.83, 6.65, 4.397, 4440), ("K6V", 1.530, 7.02, 6.89, 4.560, 4300),
    ("K7V", 1.700, 7.57, 7.23, 4.810, 4100), ("K8V", 1.730, 7.74, 7.40, 4.950, 3990),
    ("K9V", 1.790, 8.03, 7.49, 5.010, 3930), ("M0V", 1.840, 8.16, 7.65, 5.150, 3850),
    ("M0.5V", 1.970, 8.44, 7.91, 5.360, 3770), ("M1V", 2.090, 8.82, 8.22, 5.640, 3660),
    ("M1.5V", 2.130, 8.98, 8.35, 5.750, 3620), ("M2V", 2.230, 9.29, 8.59, 5.980, 3560),
    ("M2.5V", 2.390, 9.67, 8.82, 6.180, 3470), ("M3V", 2.500, 10.05, 9.21, 6.550, 3430),
    ("M3.5V", 2.780, 10.87, 9.82, 7.100, 3270), ("M4V", 2.940, 11.21, 10.10, 7.360, 3210),
    ("M4.5V", 3.160, 12.04, 10.74, 7.930, 3110), ("M5V", 3.350, 12.45, 11.04, 8.200, 3060),
    ("M5.5V", 3.710, 13.35, 11.72, 8.800, 2930), ("M6V", 4.160, 14.26, 12.19, 9.220, 2810),
)

OUT_COLUMNS = ["source_id", "status", "dist_pc", "bp_rp", "dm_ms", "ks", "fbol", "allwise", "sep_wise",
               "sep_2mass", "n_neigh6", "n_neigh12", "ruwe", "bands", "chi_w1", "chi_w2", "chi_w3", "chi_w4",
               "ratio_w3", "ratio_w4", "gamma95_150", "gamma95_300", "gamma95_600", "gdet_150", "gdet_300",
               "gdet_600", "excess_bands", "excess_class", "gamma_fit_300", "bg_expect", "candidate"]
CLASSES = ("artefact", "extended", "blend", "nebular", "young", "confused", "clean")


# ------------------------------------------------------------------ small helpers

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def interp(x: float, xs, ys) -> float:
    """Linear interpolation, clamped at the ends (xs increasing)."""
    if x <= xs[0]:
        return float(ys[0])
    if x >= xs[-1]:
        return float(ys[-1])
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    t = (x - xs[lo]) / (xs[hi] - xs[lo])
    return float(ys[lo] + t * (ys[hi] - ys[lo]))


_SEQ_X = [r[1] for r in DWARF_SEQUENCE]


def ms_ridge(bprp: float) -> float:
    return interp(bprp, _SEQ_X, [r[2] for r in DWARF_SEQUENCE])


def bc_ks(bprp: float) -> float:
    return interp(bprp, _SEQ_X, [r[3] - r[4] for r in DWARF_SEQUENCE])


def photosphere(band: str, ks: float, bprp: float) -> tuple[float, float]:
    """Predicted magnitude in a WISE band and the locus scatter (mag) at this colour."""
    return ks - interp(bprp, locus.NODES, locus.LOCUS[band]), interp(bprp, locus.NODES, locus.SCATTER[band])


def mag_to_jy(band: str, m: float) -> float:
    return F0[band] * 10.0 ** (-0.4 * m)


def jy_to_mag(band: str, f: float) -> float:
    return -2.5 * math.log10(f / F0[band])


# ------------------------------------------------------------------ cross-matching and per-star inputs

def _year(jd: float) -> float:
    return 2000.0 + (jd - 2451545.0) / 365.25


def prepare(tables: dict) -> list[dict]:
    """One record per sample star with its matched 2MASS and AllWISE rows, neighbour counts and status."""
    by = {}
    for name in ("allwise", "tmass", "neighbours"):
        d = {}
        for r in tables[name]:
            d.setdefault(int(r["sid"]), []).append(r)
        by[name] = d
    recs = []
    for s in tables["sample"]:
        sid = int(s["source_id"])
        ra, dec = float(s["ra"]), float(s["dec"])
        pmra, pmdec = _f(s["pmra"]) or 0.0, _f(s["pmdec"]) or 0.0
        rec = {"source_id": sid, "ra": ra, "dec": dec, "b": _f(s["b"]), "plx": float(s["parallax"]),
               "g": _f(s["phot_g_mean_mag"]), "bp_rp": _f(s["bp_rp"]), "ruwe": _f(s["ruwe"]),
               "var_class": (s.get("phot_variable_best_class") or "").strip()}
        # AllWISE: nearest within 3 arcsec of the position at the AllWISE epoch
        pw = irdata.propagate(ra, dec, pmra, pmdec, irdata.EPOCH_ALLWISE - irdata.EPOCH_GAIA)
        best = None
        for r in by["allwise"].get(sid, []):
            sep = irdata.sep_arcsec(pw[0], pw[1], float(r["ra"]), float(r["dec"]))
            k = (round(sep, 6), int(r["cntr"]))
            if best is None or k < best[0]:
                best = (k, r)
        rec["wise"] = best[1] if best else None
        rec["sep_wise"] = best[0][0] if best else None
        # 2MASS: nearest to the position at each candidate's own epoch, within TMASS_MATCH
        best = None
        for r in by["tmass"].get(sid, []):
            p2 = irdata.propagate(ra, dec, pmra, pmdec, _year(float(r["jdate"])) - irdata.EPOCH_GAIA)
            sep = irdata.sep_arcsec(p2[0], p2[1], float(r["ra"]), float(r["dec"]))
            k = (round(sep, 6), int(r["cntr"]))
            if sep <= TMASS_MATCH and (best is None or k < best[0]):
                best = (k, r)
        rec["tmass"] = best[1] if best else None
        rec["sep_2mass"] = best[0][0] if best else None
        # Gaia DR3 neighbours (epoch 2016.0); the star itself is the row with the same source_id, or failing
        # that the nearest row within 1 arcsec and 1 mag
        p3 = irdata.propagate(ra, dec, pmra, pmdec, irdata.EPOCH_DR3 - irdata.EPOCH_GAIA)
        rows = by["neighbours"].get(sid, [])
        seps = [(irdata.sep_arcsec(p3[0], p3[1], float(r["ra_n"]), float(r["dec_n"])), int(r["nid"]), r) for r in rows]
        self_i = [i for i, x in enumerate(seps) if x[1] == sid]
        if not self_i:
            near = sorted((x[0], x[1], i) for i, x in enumerate(seps)
                          if x[0] <= 1.0 and rec["g"] is not None and abs((_f(x[2]["g_n"]) or 99) - rec["g"]) <= 1.0)
            self_i = [near[0][2]] if near else []
        others = [x for i, x in enumerate(seps) if i not in self_i]
        rec["n_neigh6"] = sum(1 for x in others if x[0] <= NEIGH_BEAM["w3"])
        rec["n_neigh12"] = sum(1 for x in others if x[0] <= NEIGH_BEAM["w4"])
        recs.append(rec)
    # an AllWISE source matched to more than one sample star is a blend for all of them
    owners = {}
    for rec in recs:
        if rec["wise"] is not None:
            owners.setdefault(rec["wise"]["cntr"], []).append(rec["source_id"])
    for rec in recs:
        rec["shared_wise"] = rec["wise"] is not None and len(owners[rec["wise"]["cntr"]]) > 1
    return recs


def sky_noise_medians(recs: list[dict]) -> dict:
    """Shard median of the AllWISE W3 and W4 sky noise (w3sigsk, w4sigsk) over matched stars."""
    out = {}
    for b in ("w3", "w4"):
        v = sorted(x for x in (_f(r["wise"][f"{b}sigsk"]) for r in recs if r["wise"] is not None) if x is not None)
        out[b] = v[len(v) // 2] if v else None
    return out


class Background:
    """AllWISE source counts brighter than a magnitude in a 1-degree cone: the chance that an unrelated source
    (background galaxy, cirrus knot, other star) bright enough to fake an excess lies within the blend radius."""

    def __init__(self, density_rows: list[dict]):
        self.bins = {"w3": {}, "w4": {}}
        self.area = None
        for r in density_rows:
            self.bins[r["band"]][int(float(r["m4"]))] = int(r["n"])
            rad = math.radians(float(r["radius"]))
            self.area = 2 * math.pi * (1 - math.cos(rad)) * (180 / math.pi * 3600) ** 2   # arcsec^2

    def expect(self, band: str, excess_jy: float) -> float | None:
        """Expected number of unrelated sources at least as bright as excess_jy within BLEND_R of a star."""
        if band not in self.bins or self.area is None or excess_jy is None or excess_jy <= 0:
            return None
        m = jy_to_mag(band, excess_jy)
        n = sum(c for k, c in self.bins[band].items() if k / 4.0 < m)   # partial bin counted: conservative
        return n / self.area * math.pi * BLEND_R[band] ** 2

    def min_flux(self, band: str) -> float:
        """Smallest excess (Jy) whose expect() is below BG_MAX: the bright edge of the first quarter-magnitude
        bin at which the cumulative count reaches BG_MAX. 0 if the cone holds too few sources to reach it."""
        if band not in self.bins or self.area is None:
            return 0.0
        per = math.pi * BLEND_R[band] ** 2 / self.area
        cum = 0
        for k in sorted(self.bins[band]):
            cum += self.bins[band][k]
            if cum * per >= BG_MAX:
                return mag_to_jy(band, k / 4.0)
        return 0.0


# ------------------------------------------------------------------ scoring

def status_of(rec: dict) -> str:
    """Why a star is or is not scored (in this order)."""
    if rec["bp_rp"] is None or rec["g"] is None or not (BPRP_MIN <= rec["bp_rp"] <= BPRP_MAX):
        return "no_colour"
    mg = rec["g"] + 5.0 * math.log10(rec["plx"] / 100.0)
    rec["dm_ms"] = ms_ridge(rec["bp_rp"]) - mg
    if not (DM_MS_LO <= rec["dm_ms"] <= DM_MS_HI):
        return "off_ms"
    t = rec["tmass"]
    if t is None:
        return "no_2mass"
    if not (len(t["ph_qual"]) == 3 and t["ph_qual"][2] in KS_QUAL and t["cc_flg"][2:3] == "0"
            and t["rd_flg"][2:3] in ("1", "2") and _f(t["k_m"]) is not None and _f(t["k_msigcom"]) is not None):
        return "no_anchor"
    if rec["wise"] is None:
        return "no_wise"
    return "scored"


def band_data(rec: dict, band: str) -> dict | None:
    """Observed and predicted flux of one band, or None if the band is unusable."""
    w, i = rec["wise"], int(band[1]) - 1
    m, q = _f(w[f"{band}mpro"]), w["ph_qual"][i:i + 1]
    if m is None or q not in ("A", "B", "C", "U"):
        return None
    if m < SAT_MAG[band] or (_f(w[f"{band}sat"]) or 0.0) > 0.0:
        return None
    ks, sks = float(rec["tmass"]["k_m"]), float(rec["tmass"]["k_msigcom"])
    mp, sloc = photosphere(band, ks, rec["bp_rp"])
    fp = mag_to_jy(band, mp)
    sm = max(fp * LN10_4 * math.hypot(sks, sloc), FLOOR[band] * fp)
    d = {"q": q, "fphot": fp, "smodel": sm, "snr": _f(w[f"{band}snr"]) or 0.0}
    if q == "U" or _f(w[f"{band}sigmpro"]) is None:
        d.update(upper=True, fobs=None, fl=mag_to_jy(band, m), sobs=mag_to_jy(band, m) / 2.0)
        d["stot"] = math.hypot(d["sobs"], sm)
        d["chi"] = None
    else:
        fo = mag_to_jy(band, m)
        so = fo * LN10_4 * float(w[f"{band}sigmpro"])
        d.update(upper=False, fobs=fo, sobs=so, stot=math.hypot(so, sm))
        d["chi"] = (fo - fp) / d["stot"]
    return d


def gamma95(bd: dict, fbol: float) -> dict:
    """Largest gamma at each T keeping every usable band within NSIG_LIMIT sigma of the photosphere."""
    out = {}
    for j, T in enumerate(TEMPS):
        best = None
        for b, d in bd.items():
            if d["upper"]:
                allowed = max(d["fl"] - d["fphot"], 0.0) + NSIG_LIMIT * d["smodel"]
            else:
                allowed = max(d["fobs"] - d["fphot"], 0.0) + NSIG_LIMIT * d["stot"]
            g = allowed / (fbol * BAND_K[b][j])
            best = g if best is None else min(best, g)
        out[T] = best
    return out


def need_flux(d: dict, band: str, conf: float = 0.0) -> float:
    """Flux (Jy) that must be added to a band to reach CHI_EXCESS and SNR_EXCESS, and to leave an excess of at
    least `conf` (the confusion limit, Background.min_flux); 0 if the band already meets all three."""
    base = d["fphot"] if d["upper"] else d["fobs"]        # flux before injection; a non-detection at the photosphere
    return max(CHI_EXCESS * d["stot"] - (base - d["fphot"]), SNR_EXCESS[band] * d["sobs"] - base,
               conf - (base - d["fphot"]), 0.0)


def band_flags(rec: dict, band: str, neb: dict, excess: float | None = None, bg=None) -> list[str]:
    """Ladder classes that apply to an excess in this band (several may apply; the first in CLASSES wins)."""
    w, i = rec["wise"], int(band[1]) - 1
    out = []
    if w["cc_flags"][i:i + 1] not in ("0", "") or (w["moon_lev"][i:i + 1] or "0") >= "5":
        out.append("artefact")
    if (w["ext_flg"] or "0") != "0" or (rec["tmass"]["gal_contam"] or "0") != "0" \
            or (_f(w[f"{band}rchi2"]) or 0.0) > RCHI2_MAX:
        out.append("extended")
    nb = int(_f(w["nb"]) or 1)
    neigh = rec["n_neigh12"] if band == "w4" else rec["n_neigh6"]
    if nb > 1 or rec["shared_wise"] or (rec["sep_wise"] or 0.0) > WISE_SEP_MAX or neigh > 0:
        out.append("blend")
    if band in neb and neb[band] and (_f(w[f"{band}sigsk"]) or 0.0) > NEB_RATIO * neb[band]:
        out.append("nebular")
    if "YSO" in rec["var_class"].upper():
        out.append("young")
    if excess is not None and bg is not None and band in BLEND_R and (bg.expect(band, excess) or 0.0) >= BG_MAX:
        out.append("confused")
    return out


def score(rec: dict, neb: dict, bg: Background) -> dict:
    """The output row of one sample star."""
    st = status_of(rec)
    row = {c: None for c in OUT_COLUMNS}
    row.update(source_id=rec["source_id"], status=st, dist_pc=1000.0 / rec["plx"], bp_rp=rec["bp_rp"],
               dm_ms=rec.get("dm_ms"), ruwe=rec["ruwe"], n_neigh6=rec["n_neigh6"], n_neigh12=rec["n_neigh12"],
               sep_wise=rec["sep_wise"], sep_2mass=rec["sep_2mass"],
               allwise=rec["wise"]["designation"] if rec["wise"] else None, candidate=False)
    if rec["tmass"] is not None:
        row["ks"] = _f(rec["tmass"]["k_m"])
    if st != "scored":
        return row
    fbol = FBOL0 * 10.0 ** (-0.4 * (float(rec["tmass"]["k_m"]) + bc_ks(rec["bp_rp"])))
    row["fbol"] = fbol
    bd = {b: d for b in BANDS if (d := band_data(rec, b)) is not None}
    row["bands"] = "".join(b[1] for b in bd)
    for b, d in bd.items():
        row[f"chi_{b}"] = d["chi"]
    for b in ("w3", "w4"):
        if b in bd and not bd[b]["upper"]:
            row[f"ratio_{b}"] = bd[b]["fobs"] / bd[b]["fphot"]
    if not bd:
        row["status"] = "no_band"
        return row
    g95 = gamma95(bd, fbol)
    for T in TEMPS:
        row[f"gamma95_{T}"] = g95[T]
    # excess and its class
    exc = [b for b in EXCESS_BANDS if b in bd and not bd[b]["upper"] and bd[b]["q"] in ("A", "B")
           and bd[b]["chi"] >= CHI_EXCESS and bd[b]["snr"] >= SNR_EXCESS[b]]
    flags = {b: band_flags(rec, b, neb) for b in EXCESS_BANDS if b in bd}     # star and band flags, no excess yet
    if exc:
        row["excess_bands"] = "".join(b[1] for b in exc)
        cls = {b: next((c for c in CLASSES if c in band_flags(rec, b, neb, bd[b]["fobs"] - bd[b]["fphot"], bg)), "clean")
               for b in exc}
        # clean if any excess band is clean on its own; otherwise the class of the most significant excess band
        row["excess_class"] = "clean" if "clean" in cls.values() else cls[max(exc, key=lambda b: (bd[b]["chi"], b))]
        row["candidate"] = row["excess_class"] == "clean"
        best = max(exc, key=lambda b: (bd[b]["chi"], b))
        ex = bd[best]["fobs"] - bd[best]["fphot"]
        row["gamma_fit_300"] = ex / (fbol * BAND_K[best][1])
        row["bg_expect"] = bg.expect(best, ex)
    else:
        row["excess_class"] = "none"
        # expected number of unrelated AllWISE sources bright enough to turn this star into a clean candidate
        # (summed over the bands that could; summed over a shard it is the chance-alignment budget of the clean class)
        e = [bg.expect(b, max(need_flux(bd[b], b, bg.min_flux(b)), 1e-9)) for b in BLEND_R
             if b in bd and not flags[b] and bd[b]["q"] in ("A", "B", "C", "U")]
        e = [x for x in e if x is not None]
        row["bg_expect"] = sum(e) if e else None
    # gamma_det: smallest gamma that makes this star a clean candidate (bands whose flags are all clear)
    for j, T in enumerate(TEMPS):
        best = None
        for b in EXCESS_BANDS:
            if b not in bd or flags[b] or bd[b]["q"] not in ("A", "B", "C", "U"):
                continue
            need = need_flux(bd[b], b, bg.min_flux(b) if b in BLEND_R else 0.0)
            g = need / (fbol * BAND_K[b][j])
            best = g if best is None else min(best, g)
        row[f"gdet_{T}"] = best
    return row


def score_shard(tables: dict) -> list[dict]:
    recs = prepare(tables)
    neb = sky_noise_medians(recs)
    bg = Background(tables["density"])
    return [score(r, neb, bg) for r in recs]


def summary(rows: list[dict]) -> dict:
    sc = [r for r in rows if r["status"] == "scored"]
    out = {"n_sample": len(rows), "n_scored": len(sc)}
    for st in ("no_colour", "off_ms", "no_2mass", "no_anchor", "no_wise", "no_band"):
        out[f"n_{st}"] = sum(1 for r in rows if r["status"] == st)
    out["n_excess"] = sum(1 for r in sc if r["excess_class"] not in (None, "none"))
    for c in CLASSES:
        out[f"n_{c}"] = sum(1 for r in sc if r["excess_class"] == c)
    for b in ("w3", "w4"):
        out[f"n_deficit_{b}"] = sum(1 for r in sc if r[f"chi_{b}"] is not None and r[f"chi_{b}"] <= -CHI_EXCESS)
    out["bg_expect_sum"] = round(sum(r["bg_expect"] or 0.0 for r in sc if r["excess_class"] == "none"), 6)
    for lim in (1e-4, 1e-3, 1e-2):
        out[f"n_gamma95_300_below_{lim:g}"] = sum(1 for r in sc if r["gamma95_300"] is not None and r["gamma95_300"] < lim)
        out[f"n_gdet_300_below_{lim:g}"] = sum(1 for r in sc if r["gdet_300"] is not None and r["gdet_300"] < lim)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with the five <shard>.*.csv.gz tables saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--out", default="out")
    a = ap.parse_args(argv)
    t0 = time.time()
    irdata.parse_key(a.shard)
    info = {}
    if a.input:
        tables = fetch.load_inputs(a.input, a.shard)
    else:
        tables, info = fetch.fetch_shard(a.shard)
        if a.save_input:
            fetch.save_inputs(a.save_input, a.shard, tables)
    rows = score_shard(tables)
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="source_id")
    sample = {int(s["source_id"]): s for s in tables["sample"]}
    cands = sorted((r for r in rows if r["candidate"]),
                   key=lambda r: (-max(x for x in (r["chi_w3"], r["chi_w4"]) if x is not None), r["source_id"]))
    cands = [canonical.candidate(
        r["source_id"], max(x for x in (r["chi_w3"], r["chi_w4"]) if x is not None),
        _f(sample[r["source_id"]]["ra"]), _f(sample[r["source_id"]]["dec"]), EPOCH, f"gaia_dr4:{r['source_id']}",
        allwise=r["allwise"], dist_pc=r["dist_pc"], bp_rp=r["bp_rp"], excess_bands=r["excess_bands"],
        chi_w2=r["chi_w2"], chi_w3=r["chi_w3"], chi_w4=r["chi_w4"], ratio_w3=r["ratio_w3"], ratio_w4=r["ratio_w4"],
        gamma_fit_300=r["gamma_fit_300"], bg_expect=r["bg_expect"], ruwe=r["ruwe"],
        pmra=_f(sample[r["source_id"]]["pmra"]), pmdec=_f(sample[r["source_id"]]["pmdec"]))
        for r in cands]
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/{a.shard}.*)" if a.input else "")
    ans = canonical.shard_answer(path, len(tables["sample"]), cands, release, runtime_s=time.time() - t0,
                                 packages=())
    ans["summary"] = summary(rows)
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    s = ans["summary"]
    print(f"{a.shard}: {s['n_sample']} sample stars, {s['n_scored']} scored, {s['n_excess']} with excess "
          f"({', '.join(f'{c} {s[f'n_{c}']}' for c in CLASSES)}), {len(cands)} candidates, "
          f"digest {ans['digest']}, {time.time() - t0:.1f} s")
    if info:
        print("fetch: " + json.dumps(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
