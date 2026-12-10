"""Search for solar-lens relays aimed at the nearest stars in archival radio and optical data (SETI Commons core
search core-sgl-antipode-archival-coverage).

One shard is one nearby stellar system (or one well-separated part of it) from targets.json. For each of its stars
the pipeline predicts where a relay on the star's solar-gravitational-lens line would appear (relaytrack.py: relay
distance 550-1000 AU, aimed anywhere between the star's apparent and its point-ahead position) and asks, archive by
archive and epoch by epoch:

1. Coverage and limits: did the survey look at the predicted position at that epoch, and how faint a source would it
   have seen there (radio flux density, optical AB magnitude, converted to the power a relay at 550 and 1000 AU
   would have to send toward the inner Solar System)?
2. Track-following sources: is there a detection that sits on the predicted track at its own epoch, is absent from
   the same sky position at epochs when the track was elsewhere, and is seen again on another night at the position
   the same relay (one distance, one aim) predicts? Only such a link is a candidate.

Archives: VLASS Quick Look images (3 GHz, all epochs, CADC), Pan-STARRS1 DR2 single-epoch detections (MAST),
SkyMapper DR4 single-epoch photometry, and the NVSS, FIRST, TGSS ADR1, LoTSS DR2 and RACS-low DR1 catalogues
(VizieR). Constants are pre-registered (preregistration.md) and must agree with it.

Usage (from this folder):
    python search.py --shard s02-Barnard-s-Star                       # live
    python search.py --shard s02-Barnard-s-Star --save-input cache    # also keep the inputs
    python search.py --shard s02-Barnard-s-Star --input cache         # offline rerun, same digest
Writes out/<shard>.csv (canonical, one row per coverage unit, on-track detection and link) and
out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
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
import archives   # noqa: E402
import relaytrack as rt   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (preregistration.md)
TARGETS = HERE / "targets.json"
TOL_OPT = 1.0            # arcsec: optical detection on the track (Pan-STARRS1, SkyMapper)
TOL_VLASS = 2.0          # arcsec: VLASS peak on the track
S_MIN = 10.0             # arcsec: linked detections must sit at predicted positions at least this far apart
N_NIGHTS_OPT = 3         # an optical link needs detections on at least 3 different nights (MJD floor)
N_NIGHTS_VLASS = 2       # a VLASS link needs peaks in at least 2 different images taken on different days
F_DET_MIN = 0.5          # ... and must be detected on >= half of the covered nights/epochs deep enough to see it
STATIC_N = 1             # optical: >= 1 detection at the same place (within TOL_OPT) on another night when the
                         # track was > S_MIN away makes a detection "stationary"
SNR_OPT = 5.0            # optical detections used: S/N >= 5
SM_FLAGS_MAX = 3         # SkyMapper flags <= 3 (deblended / with neighbours allowed; saturation and edges not)
VLASS_SNR = 5.0          # VLASS peaks: image / rms >= 5 inside the track region
VLASS_STATIC_SNR = 4.0   # a VLASS peak is stationary if another epoch shows >= 4 sigma at its position while
                         # the track was > S_MIN away
COVER_MIN = 3            # optical: a night covers the track if >= 3 detections lie in the region (+30") that night
MLIM_PCT = 90.0          # optical limiting magnitude of a night and filter: 90th percentile of detected magnitudes
MLIM_NMIN = 20           # ... when at least 20 detections; else the nominal single-epoch depth below
CONE_MARGIN = 60.0       # arcsec added to every archive query radius
LIMIT_NSIG = 5.0         # radio image limit: 5 x median rms in the region
VLASS_COVER_FRAC = 0.9   # an image covers the track if >= 90% of the region's sample points have finite rms

PS1_WINDOW = (54900.0, 57200.0)       # MJD range of PS1 3pi single-epoch detections (2009-2015)
SKYMAPPER_WINDOW = (56700.0, 59800.0)  # MJD range of SkyMapper DR4 images (2014-2022)
VLASS_WINDOWS = {                     # MJD ranges of dated Quick Look planes per half-epoch (CADC TAP, 2026-12-09);
    "VLASS1.1": (58004.03, 58169.66),  # used only for planes without their own time bounds
    "VLASS1.2": (58547.84, 58680.97), "VLASS2.1": (59026.98, 59177.70), "VLASS2.2": (59482.97, 59631.91),
    "VLASS3.1": (59957.34, 60114.96), "VLASS3.2": (60430.01, 60588.95), "VLASS4.1": (60913.75, 61002.60)}
VLASS_BAND = (2.0e9, 4.0e9)           # Hz
# Optical bands: (pivot wavelength nm, width nm, nominal 5-sigma single-epoch depth AB)
PS1_BANDS = {"g": (481., 148., 22.0), "r": (617., 139., 21.8), "i": (752., 129., 21.5), "z": (866., 104., 20.9),
             "y": (962., 83., 19.7)}
SM_BANDS = {"u": (350., 43., 19.5), "v": (384., 31., 19.5), "g": (510., 156., 21.0), "r": (617., 156., 21.0),
            "i": (779., 140., 20.5), "z": (916., 84., 19.5)}
# Radio catalogues: VizieR table, columns, flux column (mJy), noise column (mJy/beam) and k (limit = k x median
# noise of the cone's sources; nominal limit if no noise column), frequency Hz, bandwidth Hz, on-track tolerance
# (arcsec), date column (MJD; JD for FIRST) or undated observing window (MJD), declination coverage.
CATALOGS = {
    "nvss": dict(table="VIII/65/nvss", cols=["NVSS", "S1.4"], id="NVSS", flux="S1.4", noise=None, k=None,
                 nominal=2.5, freq=1.4e9, bw=42e6, tol=15.0, date=None, window=(49231., 50387.), dec=(-40.5, 90.)),
    "first": dict(table="VIII/92/first14", cols=["FIRST", "Fint", "Rms", "Ep(JD)"], id="FIRST", flux="Fint",
                  noise="Rms", k=5.0, nominal=1.0, freq=1.4e9, bw=42e6, tol=2.0, date="Ep(JD)", jd=True,
                  window=(49100., 55900.), dec=(-11., 90.)),
    "tgss": dict(table="J/A+A/598/A78/table3", cols=["TGSSADR", "Stotal", "Noise"], id="TGSSADR", flux="Stotal",
                 noise="Noise", k=7.0, nominal=24.5, freq=147.5e6, bw=16.7e6, tol=8.0, date=None,
                 window=(55287., 56017.), dec=(-53., 90.)),
    "lotss2": dict(table="J/A+A/659/A1/catalog", cols=["Source", "SpeakTot", "Islrms"], id="Source",
                   flux="SpeakTot", noise="Islrms", k=5.0, nominal=0.42, freq=144e6, bw=48e6, tol=2.0, date=None,
                   window=(56800., 58884.), dec=(-1., 90.)),
    "racs_low": dict(table="J/other/PASA/38.58/gausscut", cols=["GID", "Ftot", "Noise", "MJD"], id="GID",
                     flux="Ftot", noise="Noise", k=5.0, nominal=1.25, freq=887.5e6, bw=288e6, tol=8.0, date="MJD",
                     window=(58580., 58960.), dec=(-90., 41.)),
}
VLASS_CUT_MARGIN = 90.0  # arcsec around the region in each VLASS cutout (noise estimate)
STAMP_PX = 15            # VLASS stamp (pixels) for the stationary test outside a cutout
UNDATED_STEP_D = 5.0     # undated catalogue: track sampled every 5 days through the observing window
AU_M = 1.495978707e11
C_MS = 299792458.0
DATA_RELEASE = ("VLASS Quick Look epochs 1.1-4.1 (NRAO via CADC); Pan-STARRS1 DR2 detection table (MAST); "
                "SkyMapper DR4; NVSS, FIRST 2014, TGSS ADR1, LoTSS DR2, RACS-low DR1 (VizieR); "
                "star list targets.json (Reyle et al. 2021 + Gaia DR4)")
OUT_COLUMNS = ["id", "kind", "track", "archive", "unit", "cls", "mjd", "ra", "dec", "covered", "n_epochs", "limit",
               "limit_unit", "eirp_550_w", "eirp_1000_w", "value", "z_au", "tau_yr", "resid_arcsec", "n_static",
               "n_members", "n_nights", "span_arcsec", "note"]


# ------------------------------------------------------------------ helpers

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def eirp(flux_w_m2: float | None, z_au: float) -> float | None:
    """Power (W) an isotropic emitter at z AU must radiate for flux flux_w_m2 at Earth (for a beamed transmitter
    aimed at the inner Solar System: its EIRP)."""
    if flux_w_m2 is None:
        return None
    return 4.0 * math.pi * (z_au * AU_M) ** 2 * flux_w_m2


def ab_to_w_m2(mag: float, lam_nm: float, width_nm: float) -> float:
    fnu = 3631e-26 * 10 ** (-0.4 * mag)
    dnu = C_MS * width_nm * 1e-9 / (lam_nm * 1e-9) ** 2
    return fnu * dnu


def load_shard(key: str) -> dict:
    t = json.loads(TARGETS.read_text(encoding="utf-8"))
    for s in t["shards"]:
        if s["key"] == key:
            return s["spec"]
    raise KeyError(f"shard {key} is not in targets.json")


def make_tracks(spec: dict, sun_shift_days: float = 0.0) -> list[tuple[str, rt.Track]]:
    out = []
    for c in spec["components"]:
        out.append((tag(c["name"]), rt.Track(rt.Star.from_dict(c), sun_shift_days=sun_shift_days)))
    return out


def tag(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name).strip("_")


def query_circle(tracks, mjd_lo, mjd_hi, step=5.0):
    """(ra, dec, radius_arcsec) of one circle holding every track's region over the MJD window."""
    cs, rs = [], []
    for _, tr in tracks:
        mid, r = tr.outline_radius(mjd_lo, mjd_hi, step)
        cs.append(rt.radec_to_vec(*tr.plane.deproject(mid)))
        rs.append(r)
    c0 = cs[0]
    R = max(math.degrees(math.acos(min(1.0, float(c @ c0)))) * 3600 + r for c, r in zip(cs, rs))
    ra, dec = rt.vec_to_radec(c0)
    return float(ra), float(dec), R + CONE_MARGIN


class Inputs:
    """Live fetches, recorded for --save-input, or replayed from a saved folder (--input)."""

    def __init__(self, folder: Path | None, key: str):
        self.offline = folder is not None
        self.allow_missing = False     # calibrate.py / completeness.py: a stamp the saved inputs lack counts as no data
        self.key = key
        self.store, self.arrays = {}, {}
        if self.offline:
            with gzip.open(Path(folder) / f"{key}.inputs.json.gz", "rt", encoding="utf-8") as f:
                self.store = json.load(f)
            p = Path(folder) / f"{key}.vlass.npz"
            if p.exists():
                with np.load(p) as z:
                    self.arrays = {k: z[k] for k in z.files}

    def get(self, name: str, fn):
        if self.offline:
            v = self.store[name]
            if isinstance(v, dict) and "__error__" in v:
                raise archives.ArchiveError(v["__error__"])
            return v
        try:
            v = fn()
        except archives.ArchiveError as e:
            self.store[name] = {"__error__": str(e)}
            raise
        self.store[name] = v
        return v

    def get_image(self, name: str, fn):
        if self.offline:
            return self.store[name], self.arrays[name].astype(np.float64)
        h, a = fn()
        a32 = a.astype(np.float32)
        self.store[name] = h
        self.arrays[name] = a32
        return h, a32.astype(np.float64)

    def save(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        with gzip.open(folder / f"{self.key}.inputs.json.gz", "wt", encoding="utf-8") as f:
            json.dump(self.store, f, separators=(",", ":"), sort_keys=True)
        if self.arrays:
            np.savez_compressed(folder / f"{self.key}.vlass.npz", **self.arrays)


# ------------------------------------------------------------------ linking (shared by optical and radio)

def static_counts(xy_all, mjd_all, night_all, on_idx, f_on, tr, tol):
    """For each on-track detection: detections within tol of its position on other nights at epochs when the same
    relay would have been more than S_MIN away (evidence of a source fixed on the sky)."""
    order = np.argsort(xy_all[:, 0], kind="stable")
    xs = xy_all[order, 0]
    out = np.zeros(len(on_idx), dtype=np.int64)
    for k, i in enumerate(on_idx):
        a, b = np.searchsorted(xs, xy_all[i, 0] - tol), np.searchsorted(xs, xy_all[i, 0] + tol, side="right")
        cand = order[a:b]
        cand = cand[(np.hypot(*(xy_all[cand] - xy_all[i]).T) <= tol) & (night_all[cand] != night_all[i])]
        if len(cand) == 0:
            continue
        pred = tr.xy_frac(mjd_all[cand], np.broadcast_to(f_on[k], (len(cand), 2)))
        out[k] = int(np.sum(np.hypot(*(pred - xy_all[i]).T) > S_MIN))
    return out


def link(tr, mjd, xy, night, tol, nmin):
    """Group detections (already on the track and not stationary) into links: one relay (z, tau) that puts at least
    nmin of them, on different nights, within tol of its predicted positions, spread over >= S_MIN.
    Returns a list of (member indices, f, residuals, span)."""
    n = len(mjd)
    if n < 2:
        return []
    f1, _ = tr.fit(mjd, xy)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for i in range(n):
        others = np.arange(i + 1, n)
        others = others[night[others] != night[i]]
        if len(others) == 0:
            continue
        pred = tr.xy_frac(mjd[others], np.broadcast_to(f1[i], (len(others), 2)))
        near = others[np.hypot(*(pred - xy[others]).T) <= 3 * tol]       # cheap prefilter with i's own fit
        for j in near:
            if find(i) == find(j):          # already joined through another pair: the group fit below decides
                continue
            f, res = tr.fit_joint(mjd[[i, j]], xy[[i, j]])
            if res.max() <= tol and np.hypot(*(xy[i] - xy[j])) >= S_MIN:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        m = sorted(members)
        while True:
            f, res = tr.fit_joint(mjd[m], xy[m])
            if res.max() <= tol or len(m) <= 2:
                break
            m.pop(int(np.argmax(res)))
        nn = len(set(night[m].tolist()))
        span = float(max(np.hypot(*(xy[a] - xy[b])) for a in m for b in m))
        if res.max() <= tol and nn >= nmin and span >= S_MIN:
            out.append((m, f, res, span))
    return out


# ------------------------------------------------------------------ optical surveys

def parse_ps1(rows):
    n = len(rows)
    ra = np.array([_f(r["ra"]) or np.nan for r in rows])
    dec = np.array([_f(r["dec"]) or np.nan for r in rows])
    mjd = np.array([_f(r["obsTime"]) or np.nan for r in rows])
    flux = np.array([_f(r["psfFlux"]) or np.nan for r in rows])
    err = np.array([_f(r["psfFluxErr"]) or np.nan for r in rows])
    filt = np.array([archives.PS1_FILTERS.get(int(r["filterID"]) if r["filterID"].strip().lstrip("-").isdigit() else 0, "?")
                     for r in rows]) if n else np.array([], dtype=str)
    ids = np.array([r["detectID"] for r in rows]) if n else np.array([], dtype=str)
    ok = np.isfinite(ra) & np.isfinite(dec) & np.isfinite(mjd) & (flux > 0) & (err > 0) & (flux >= SNR_OPT * err)
    ok &= np.isin(filt, list(PS1_BANDS))
    with np.errstate(divide="ignore", invalid="ignore"):
        mag = -2.5 * np.log10(flux / 3631.0)
    return dict(ra=ra[ok], dec=dec[ok], mjd=mjd[ok], mag=mag[ok], filt=filt[ok], id=ids[ok]), PS1_BANDS


def parse_skymapper(rows):
    n = len(rows)
    ra = np.array([_f(r["ra_img"]) or np.nan for r in rows])
    dec = np.array([_f(r["decl_img"]) or np.nan for r in rows])
    mjd = np.array([_f(r["date"]) or np.nan for r in rows])
    mag = np.array([_f(r["mag_psf"]) or np.nan for r in rows])
    emag = np.array([_f(r["e_mag_psf"]) or np.nan for r in rows])
    flags = np.array([int(r["flags"]) if r["flags"].strip().lstrip("-").isdigit() else 999 for r in rows])
    filt = np.array([r["filter"].strip() for r in rows]) if n else np.array([], dtype=str)
    ids = np.array([f"{r['image_id']}:{float(r['ra_img']):.6f}:{float(r['decl_img']):+.6f}" for r in rows]) if n \
        else np.array([], dtype=str)
    ok = np.isfinite(ra) & np.isfinite(dec) & np.isfinite(mjd) & np.isfinite(mag) & (emag > 0)
    ok &= (emag <= 1.0857 / SNR_OPT) & (flags <= SM_FLAGS_MAX) & np.isin(filt, list(SM_BANDS))
    return dict(ra=ra[ok], dec=dec[ok], mjd=mjd[ok], mag=mag[ok], filt=filt[ok], id=ids[ok]), SM_BANDS


def prepare_optical(det: dict, bands: dict):
    """Sort detections, assign nights (MJD floor) and the limiting magnitude of each (night, filter)."""
    order = np.lexsort((det["id"], det["mjd"]))
    det = {k: v[order] for k, v in det.items()}
    night = np.floor(det["mjd"]).astype(np.int64)
    mlim = {}
    for nt in np.unique(night):
        sel = night == nt
        for fl in np.unique(det["filt"][sel]):
            m = det["mag"][sel & (det["filt"] == fl)]
            mlim[(int(nt), str(fl))] = (float(np.percentile(m, MLIM_PCT)) if len(m) >= MLIM_NMIN
                                        else bands[str(fl)][2])
    return det, night, mlim


def region_distance(tr, det):
    """Tangent-plane positions, distance from the region's centre at each detection's epoch, region radius."""
    xy = tr.plane.project(det["ra"], det["dec"])
    cor = tr.corners(det["mjd"])
    mid = cor.mean(axis=1)
    rad = np.max(np.hypot(cor[..., 0] - mid[:, None, 0], cor[..., 1] - mid[:, None, 1]), axis=1)
    return xy, np.hypot(*(xy - mid).T), rad


def covered_nights(night, dist, rad, det):
    """[(night, filters observed that night)] for nights with >= COVER_MIN detections in the region (+30")."""
    out = []
    for nt in np.unique(night):
        sel = night == nt
        if int(np.sum(sel & (dist <= rad + 30.0))) >= COVER_MIN:
            out.append((int(nt), sorted(set(det["filt"][sel].tolist()))))
    return out


def on_track(tr, det, night, xy, dist, rad):
    """Detections within TOL_OPT of the relay box at their epoch: (indices, box fractions, residuals, static
    counts)."""
    near = np.nonzero(dist <= rad + TOL_OPT + 1.0)[0]
    if len(near) == 0:
        return near, np.zeros((0, 2)), np.zeros(0), np.zeros(0, dtype=np.int64)
    f, res = tr.fit(det["mjd"][near], xy[near])
    ok = res <= TOL_OPT
    on = near[ok]
    nst = static_counts(xy, det["mjd"], night, on, f[ok], tr, TOL_OPT)
    return on, f[ok], res[ok], nst


def optical(survey: str, det: dict, bands: dict, tracks, rows_out: list, cands: list):
    """Coverage, limits, on-track detections and links for one optical survey."""
    if len(det["mjd"]) == 0:
        for name, _ in tracks:
            rows_out.append(dict(id=f"sum:{name}:{survey}", kind="summary", track=name, archive=survey, covered=False,
                                 n_epochs=0, note="no detections in the query cone (outside the footprint)"))
        return
    det, night, mlim = prepare_optical(det, bands)
    for name, tr in tracks:
        xy, dist, rad = region_distance(tr, det)
        nights, deepest = [], {}
        for nt, filts in covered_nights(night, dist, rad, det):
            plim = {fl: ab_to_w_m2(mlim[(int(nt), fl)], *bands[fl][:2]) for fl in filts}
            best = min(plim, key=plim.get)
            sel = night == nt
            nights.append((int(nt), best, mlim[(int(nt), best)], plim[best], filts))
            deepest[int(nt)] = max(mlim[(int(nt), fl)] for fl in filts)
            rows_out.append(dict(id=f"cov:{name}:{survey}:{int(nt)}", kind="coverage", track=name, archive=survey,
                                 unit=str(int(nt)), mjd=float(np.median(det["mjd"][sel])), covered=True,
                                 limit=mlim[(int(nt), best)], limit_unit=f"AB mag ({best})",
                                 eirp_550_w=eirp(plim[best], 550.0), eirp_1000_w=eirp(plim[best], 1000.0),
                                 note="filters " + "".join(filts)))
        nights.sort(key=lambda x: x[3])
        second = nights[N_NIGHTS_OPT - 1] if len(nights) >= N_NIGHTS_OPT else None
        rows_out.append(dict(id=f"sum:{name}:{survey}", kind="summary", track=name, archive=survey,
                             covered=len(nights) >= N_NIGHTS_OPT, n_epochs=len(nights),
                             limit=second[2] if second else None,
                             limit_unit=f"AB mag ({second[1]})" if second else None,
                             eirp_550_w=eirp(second[3], 550.0) if second else None,
                             eirp_1000_w=eirp(second[3], 1000.0) if second else None,
                             note="limit = third-deepest covered night (a link needs three nights)"))
        on, f_on, res_on, nst = on_track(tr, det, night, xy, dist, rad)
        if len(on) == 0:
            continue
        moving = on[nst < STATIC_N]
        links = link(tr, det["mjd"][moving], xy[moving], night[moving], TOL_OPT, N_NIGHTS_OPT)
        in_link = {}
        for k, (m, fj, rj, span) in enumerate(links):
            for i in m:
                in_link[int(moving[i])] = k
        for idx, fi, ri, ns in zip(on, f_on, res_on, nst):
            z, tau = tr.params(fi)
            cls = "stationary" if ns >= STATIC_N else ("linked" if int(idx) in in_link else "single_night")
            rows_out.append(dict(id=f"det:{name}:{survey}:{det['id'][idx]}", kind="detection", track=name,
                                 archive=survey, unit=str(int(night[idx])), cls=cls, mjd=float(det["mjd"][idx]),
                                 ra=float(det["ra"][idx]), dec=float(det["dec"][idx]), value=float(det["mag"][idx]),
                                 limit_unit=f"AB mag ({det['filt'][idx]})", z_au=float(z), tau_yr=float(tau),
                                 resid_arcsec=float(ri), n_static=int(ns)))
        for m, fj, rj, span in links:
            g = moving[m]
            z, tau = tr.params(fj)
            first = int(g[0])
            lid = f"link:{name}:{survey}:{det['id'][first]}"
            bright = float(np.min(det["mag"][g]))
            n_exp = sum(1 for v in deepest.values() if v >= bright)
            nn = len(set(night[g].tolist()))
            frac = nn / max(n_exp, nn)
            row = dict(id=lid, kind="link", track=name, archive=survey,
                       cls="track_following" if frac >= F_DET_MIN else "sparse_link", n_epochs=n_exp, covered=frac,
                       mjd=float(det["mjd"][first]), ra=float(det["ra"][first]), dec=float(det["dec"][first]),
                       z_au=float(z), tau_yr=float(tau), resid_arcsec=float(rj.max()), n_members=len(g),
                       n_nights=len(set(night[g].tolist())), span_arcsec=float(span),
                       value=float(np.min(det["mag"][g])), limit_unit="AB mag (brightest member)",
                       note=";".join(str(det["id"][i]) for i in g)[:1000])
            rows_out.append(row)
            if row["cls"] == "track_following":
                cands.append(row)


# ------------------------------------------------------------------ VLASS images

def vlass_label(product: str) -> str:
    return product.split(".")[0] + "." + product.split(".")[1]


def vlass(inp: Inputs, tracks, rows_out: list, cands: list, budget: dict):
    lo, hi = min(w[0] for w in VLASS_WINDOWS.values()), max(w[1] for w in VLASS_WINDOWS.values())
    ra0, dec0, R = query_circle(tracks, lo, hi)
    if dec0 < -40.5:
        for name, _ in tracks:
            rows_out.append(dict(id=f"sum:{name}:vlass", kind="summary", track=name, archive="vlass", covered=False,
                                 n_epochs=0, note="south of the VLASS footprint (dec < -40)"))
        return []
    planes = inp.get("vlass_planes", lambda: archives.vlass_images(ra0, dec0, R / 3600.0))
    images = []
    for p in planes:
        label = vlass_label(p["product"])
        if p["t0"] is not None and p["t1"] is not None:
            dates, dated = np.array([0.5 * (p["t0"] + p["t1"])]), True
        else:
            w = VLASS_WINDOWS.get(label)
            if w is None:
                continue
            dates, dated = np.arange(w[0], w[1] + UNDATED_STEP_D, UNDATED_STEP_D), False
        if inp.offline and inp.allow_missing and "sci:" + p["product"] not in inp.arrays:
            continue                       # null models and injections: a plane the real run did not cut is no data
        hdr = inp.get("hdr:" + p["product"], lambda: archives.fits_header(p["science"]))
        wcs = archives.SinWCS(hdr)
        # cutout: the region at the image date(s), plus VLASS_CUT_MARGIN for the noise estimate
        c_ra, c_dec, c_R = query_circle(tracks, float(dates.min()), float(dates.max()) + 1e-3, step=UNDATED_STEP_D)
        c_R += VLASS_CUT_MARGIN - CONE_MARGIN
        x, y = wcs.world_to_pix(c_ra, c_dec)
        rpx = c_R / wcs.pixscale_arcsec
        nx, ny = int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
        x0, x1 = max(1, int(math.floor(x - rpx)) + 1), min(nx, int(math.ceil(x + rpx)) + 1)
        y0, y1 = max(1, int(math.floor(y - rpx)) + 1), min(ny, int(math.ceil(y + rpx)) + 1)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        h_s, sci = inp.get_image("sci:" + p["product"], lambda: archives.fits_cutout(p["science"], x0, x1, y0, y1))
        cw = archives.SinWCS(h_s)
        sigma = robust_sigma(sci) * 1e3
        images.append(dict(product=p["product"], label=label, dates=dates, dated=dated, wcs=cw, sci=sci * 1e3,
                           rms=np.where(np.isfinite(sci), sigma, np.nan), sigma=sigma, plane=p, hdr=hdr))  # mJy/beam
        budget["vlass_pixels"] = budget.get("vlass_pixels", 0) + int(sci.size)
    for name, tr in tracks:
        per_label = {}
        peaks = []        # (image index, ra, dec, snr, flux, mjd)
        for k, im in enumerate(images):
            ny, nx = im["sci"].shape
            yy, xx = np.mgrid[0:ny, 0:nx]
            pra, pdec = im["wcs"].pix_to_world(xx.ravel(), yy.ravel())
            pxy = tr.plane.project(pra, pdec)
            best = np.full(len(pxy), np.inf)
            fbest = np.zeros((len(pxy), 2))
            for d in im["dates"]:
                cor = tr.corners(np.array([d]))[0]
                mid = cor.mean(0)
                rad = np.max(np.hypot(*(cor - mid).T))
                cand = np.nonzero(np.hypot(*(pxy - mid).T) <= rad + TOL_VLASS + 2 * im["wcs"].pixscale_arcsec)[0]
                if len(cand) == 0:
                    continue
                f, res = tr.fit(np.full(len(cand), d), pxy[cand])
                upd = res < best[cand]
                best[cand[upd]] = res[upd]
                fbest[cand[upd]] = f[upd]
            mask = (best <= TOL_VLASS).reshape(ny, nx)
            # coverage: sample points of the box at the image date(s)
            g = np.linspace(0, 1, 11)
            F = np.stack(np.meshgrid(g, g), -1).reshape(-1, 2)
            fin = []
            for d in im["dates"]:
                sxy = tr.xy_frac(np.full(len(F), d), F)
                sra, sdec = tr.plane.deproject(sxy)
                X, Y = im["wcs"].world_to_pix(sra, sdec)
                ix, iy = np.rint(X).astype(int), np.rint(Y).astype(int)
                inside = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
                okp = np.zeros(len(F), bool)
                okp[inside] = np.isfinite(im["rms"][iy[inside], ix[inside]]) & (im["rms"][iy[inside], ix[inside]] > 0)
                fin.append(okp.mean())
            frac = float(np.mean(fin))
            rr = im["rms"][mask]
            rr = rr[np.isfinite(rr) & (rr > 0)]
            sig = float(np.median(rr)) if len(rr) else None
            slim = LIMIT_NSIG * sig if sig is not None else None
            flux = slim * 1e-29 * (VLASS_BAND[1] - VLASS_BAND[0]) if slim is not None else None
            covered = frac >= VLASS_COVER_FRAC and sig is not None
            rows_out.append(dict(id=f"cov:{name}:vlass:{im['product']}", kind="coverage", track=name, archive="vlass",
                                 unit=im["label"], mjd=float(np.median(im["dates"])), covered=covered,
                                 limit=slim, limit_unit="mJy (5 x median rms, 2-4 GHz)",
                                 eirp_550_w=eirp(flux, 550.0), eirp_1000_w=eirp(flux, 1000.0), value=frac,
                                 note=("dated" if im["dated"] else "undated: track over the half-epoch window")))
            if covered and (im["label"] not in per_label or slim < per_label[im["label"]][0]):
                per_label[im["label"]] = (slim, flux)
            # peaks in the region
            with np.errstate(divide="ignore", invalid="ignore"):
                snr = im["sci"] / im["rms"]
            snr = np.where(np.isfinite(snr), snr, 0.0)
            pk = mask & (snr >= VLASS_SNR)
            if pk.any():
                pad = np.pad(snr, 1, constant_values=-np.inf)
                locmax = np.ones_like(pk)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if dy or dx:
                            locmax &= snr >= pad[1 + dy:1 + dy + ny, 1 + dx:1 + dx + nx]
                for iy, ix in zip(*np.nonzero(pk & locmax)):
                    y0, y1, x0, x1 = max(0, iy - 1), min(ny, iy + 2), max(0, ix - 1), min(nx, ix + 2)
                    wgt = np.clip(im["sci"][y0:y1, x0:x1], 0, None)
                    gy, gx = np.mgrid[y0:y1, x0:x1]
                    cx, cy = float((wgt * gx).sum() / wgt.sum()), float((wgt * gy).sum() / wgt.sum())
                    pra, pdec = im["wcs"].pix_to_world(cx, cy)
                    peaks.append((k, float(pra), float(pdec), float(snr[iy, ix]), float(im["sci"][iy, ix]),
                                  float(np.median(im["dates"])) if im["dated"] else None))
        labs = sorted(per_label.values(), key=lambda v: v[0])
        second = labs[N_NIGHTS_VLASS - 1] if len(labs) >= N_NIGHTS_VLASS else None
        rows_out.append(dict(id=f"sum:{name}:vlass", kind="summary", track=name, archive="vlass",
                             covered=len(labs) >= N_NIGHTS_VLASS, n_epochs=len(labs),
                             limit=second[0] if second else None, limit_unit="mJy (second-deepest epoch)",
                             eirp_550_w=eirp(second[1], 550.0) if second else None,
                             eirp_1000_w=eirp(second[1], 1000.0) if second else None,
                             note="epochs = VLASS half-epochs covering >= 90% of the region"))
        # peaks: fit, stationarity, links (dated peaks only can link)
        if not peaks:
            continue
        pk_xy = tr.plane.project(np.array([p[1] for p in peaks]), np.array([p[2] for p in peaks]))
        stat, fits = [], []
        for j, p in enumerate(peaks):
            im = images[p[0]]
            if p[5] is not None:
                f, res = tr.fit(np.array([p[5]]), pk_xy[j:j + 1])
                f, res = f[0], float(res[0])
            else:
                f, res = np.array([0.5, 0.5]), float("nan")
            ns = 0
            for k2, im2 in enumerate(images):
                if k2 == p[0] or not im2["dated"]:
                    continue
                pred = tr.xy_frac(np.array([im2["dates"][0]]), f[None])[0]
                if np.hypot(*(pred - pk_xy[j])) <= S_MIN:
                    continue
                s2 = vlass_snr_stamp(inp, im2, p[1], p[2])
                if s2 is not None and s2 >= VLASS_STATIC_SNR:
                    ns += 1
            stat.append(ns)
            fits.append((f, res))
        movable = [j for j, p in enumerate(peaks) if stat[j] == 0 and p[5] is not None]
        links = link(tr, np.array([peaks[j][5] for j in movable]), pk_xy[movable],
                     np.array([int(math.floor(peaks[j][5])) for j in movable], dtype=np.int64), TOL_VLASS,
                     N_NIGHTS_VLASS) \
            if len(movable) >= 2 else []
        linked = {movable[i] for m, *_ in links for i in m}
        for j, p in enumerate(peaks):
            im = images[p[0]]
            z, tau = tr.params(fits[j][0])
            cls = "stationary" if stat[j] else ("linked" if j in linked else "single_epoch")
            rows_out.append(dict(id=f"det:{name}:vlass:{im['product']}:{p[1]:.5f}:{p[2]:+.5f}", kind="detection",
                                 track=name, archive="vlass", unit=im["label"], cls=cls, mjd=p[5], ra=p[1], dec=p[2],
                                 value=p[4], limit=p[3], limit_unit="peak mJy/beam; limit column = S/N",
                                 z_au=float(z) if p[5] is not None else None,
                                 tau_yr=float(tau) if p[5] is not None else None,
                                 resid_arcsec=fits[j][1] if p[5] is not None else None, n_static=stat[j]))
        for m, fj, rj, span in links:
            g = [movable[i] for i in m]
            z, tau = tr.params(fj)
            p0 = peaks[g[0]]
            peak = max(peaks[i][4] for i in g)
            n_exp = sum(1 for v in per_label.values() if v[0] <= peak)
            nn = len({images[peaks[i][0]]["label"] for i in g})
            frac = nn / max(n_exp, nn)
            row = dict(id=f"link:{name}:vlass:{images[p0[0]]['product']}:{p0[1]:.5f}:{p0[2]:+.5f}", kind="link",
                       track=name, archive="vlass", cls="track_following" if frac >= F_DET_MIN else "sparse_link",
                       n_epochs=n_exp, covered=frac, mjd=p0[5], ra=p0[1], dec=p0[2],
                       z_au=float(z), tau_yr=float(tau), resid_arcsec=float(rj.max()), n_members=len(g),
                       n_nights=len({int(math.floor(peaks[i][5])) for i in g}), span_arcsec=float(span),
                       value=max(peaks[i][4] for i in g), limit_unit="mJy/beam (brightest member)",
                       note=";".join(images[peaks[i][0]]["product"] for i in g))
            rows_out.append(row)
            if row["cls"] == "track_following":
                cands.append(row)
    return images


def robust_sigma(a) -> float:
    v = a[np.isfinite(a)]
    if len(v) < 50:
        return float("nan")
    return float(1.4826 * np.median(np.abs(v - np.median(v))))


def vlass_snr_stamp(inp: Inputs, im, ra, dec):
    """Largest S/N within one pixel of (ra, dec) in a VLASS image: from its cutout when the position is inside it,
    else from a STAMP_PX x STAMP_PX stamp of the full image (fetched once and kept with the inputs)."""
    X, Y = im["wcs"].world_to_pix(ra, dec)
    ix, iy = int(round(float(X))), int(round(float(Y)))
    h, w = im["sci"].shape
    if 1 <= ix < w - 1 and 1 <= iy < h - 1:
        sub = im["sci"][iy - 1:iy + 2, ix - 1:ix + 2]
    else:
        fw = archives.SinWCS(im["hdr"])
        FX, FY = fw.world_to_pix(ra, dec)
        fx, fy = int(round(float(FX))) + 1, int(round(float(FY))) + 1     # 1-based
        nx, ny = int(im["hdr"]["NAXIS1"]), int(im["hdr"]["NAXIS2"])
        hp = STAMP_PX // 2
        if not (1 + hp <= fx <= nx - hp and 1 + hp <= fy <= ny - hp):
            return None
        name = f"stamp:{im['product']}:{fx}:{fy}"
        if inp.offline and inp.allow_missing and name not in inp.arrays:
            return None
        _, st = inp.get_image(name, lambda: archives.fits_cutout(im["plane"]["science"], fx - hp, fx + hp,
                                                                 fy - hp, fy + hp))
        sub = st[hp - 1:hp + 2, hp - 1:hp + 2] * 1e3
    if not np.isfinite(im["sigma"]) or im["sigma"] <= 0 or not np.isfinite(sub).any():
        return None
    return float(np.nanmax(sub) / im["sigma"])


def vlass_snr_at(images, ra, dec):
    """Largest S/N within one pixel of (ra, dec) in each VLASS image (None where not covered)."""
    out = []
    for im in images:
        X, Y = im["wcs"].world_to_pix(ra, dec)
        ix, iy = int(round(float(X))), int(round(float(Y)))
        h, w = im["sci"].shape
        if 1 <= ix < w - 1 and 1 <= iy < h - 1:
            with np.errstate(divide="ignore", invalid="ignore"):
                s = np.nanmax(im["sci"][iy - 1:iy + 2, ix - 1:ix + 2] / im["rms"][iy - 1:iy + 2, ix - 1:ix + 2])
            out.append(float(s) if np.isfinite(s) else None)
        else:
            out.append(None)
    return out


# ------------------------------------------------------------------ radio catalogues

def catalogues(inp: Inputs, tracks, rows_out: list, images: list):
    got = {}
    for cname, c in CATALOGS.items():
        lo, hi = c["window"]
        ra0, dec0, R = query_circle(tracks, lo, hi)
        R = max(R, 600.0 + CONE_MARGIN)
        if not (c["dec"][0] <= dec0 <= c["dec"][1]):
            got[cname] = None
            continue
        try:
            rows = inp.get(f"cat:{cname}", lambda: archives.vizier_cone(c["table"], ra0, dec0, R, c["cols"]))
        except archives.ArchiveError as e:
            got[cname] = ("error", str(e))
            continue
        got[cname] = rows
    for name, tr in tracks:
        srcs = {}
        for cname, c in CATALOGS.items():
            rows = got[cname]
            if rows is None or (isinstance(rows, tuple)):
                note = "outside the declination range" if rows is None else f"archive error: {rows[1][:200]}"
                rows_out.append(dict(id=f"sum:{name}:{cname}", kind="summary", track=name, archive=cname,
                                     covered=False, n_epochs=0, note=note))
                continue
            ra = np.array([_f(r["_RAJ2000"]) for r in rows], dtype=float)
            dec = np.array([_f(r["_DEJ2000"]) for r in rows], dtype=float)
            noise = [_f(r.get(c["noise"])) for r in rows] if c["noise"] else []
            noise = [v for v in noise if v is not None]
            slim = c["k"] * float(np.median(noise)) if noise else c["nominal"]
            flux = slim * 1e-29 * c["bw"]
            footprint = len(rows) > 0
            if c["date"]:
                dts = np.array([(_f(r[c["date"]]) - 2400000.5) if c.get("jd") else _f(r[c["date"]]) for r in rows],
                               dtype=float)
                note = f"dated per source; median epoch MJD {np.median(dts):.0f}" if len(dts) else "no sources"
            else:
                dts = None
                note = f"undated: track over MJD {c['window'][0]:.0f}-{c['window'][1]:.0f}"
            rows_out.append(dict(id=f"sum:{name}:{cname}", kind="summary", track=name, archive=cname,
                                 covered=footprint, n_epochs=1 if footprint else 0, limit=slim if footprint else None,
                                 limit_unit=f"mJy ({c['freq'] / 1e6:.0f} MHz)",
                                 eirp_550_w=eirp(flux, 550.0) if footprint else None,
                                 eirp_1000_w=eirp(flux, 1000.0) if footprint else None,
                                 note=note + ("" if footprint else "; no sources in the cone: outside the footprint")))
            if not len(rows):
                continue
            xy = tr.plane.project(ra, dec)
            if dts is not None:
                f, res = tr.fit(dts, xy)
            else:
                grid = np.arange(c["window"][0], c["window"][1] + UNDATED_STEP_D, UNDATED_STEP_D)
                res = np.full(len(rows), np.inf)
                f = np.zeros((len(rows), 2))
                for d in grid:
                    fd, rd = tr.fit(np.full(len(rows), d), xy)
                    upd = rd < res
                    res[upd], f[upd] = rd[upd], fd[upd]
            for i in np.nonzero(res <= c["tol"])[0]:
                srcs[(cname, i)] = (rows[i], ra[i], dec[i], f[i], res[i], dts[i] if dts is not None else None)
        # stationarity: the same position in another catalogue or >= 4 sigma in a VLASS image
        for (cname, i), (r, ra_i, dec_i, f_i, res_i, dt) in sorted(srcs.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            c = CATALOGS[cname]
            others = []
            for oname, oc in CATALOGS.items():
                orows = got[oname]
                if oname == cname or not orows or isinstance(orows, tuple):
                    continue
                ora = np.array([_f(x["_RAJ2000"]) for x in orows], dtype=float)
                odec = np.array([_f(x["_DEJ2000"]) for x in orows], dtype=float)
                sep = np.degrees(np.arccos(np.clip(rt.radec_to_vec(ora, odec) @ rt.radec_to_vec(ra_i, dec_i), -1, 1))) * 3600
                if np.any(sep <= c["tol"] + oc["tol"]):
                    others.append(oname)
            vs = [s for s in vlass_snr_at(images, ra_i, dec_i) if s is not None and s >= VLASS_STATIC_SNR]
            if vs:
                others.append("vlass")
            z, tau = tr.params(f_i)
            rows_out.append(dict(id=f"det:{name}:{cname}:{r[c['id']]}", kind="detection", track=name, archive=cname,
                                 cls="stationary" if others else "single_epoch", mjd=dt, ra=float(ra_i),
                                 dec=float(dec_i), value=_f(r[c["flux"]]), limit_unit="mJy",
                                 z_au=float(z), tau_yr=float(tau), resid_arcsec=float(res_i), n_static=len(others),
                                 note=("also in " + ",".join(others)) if others else
                                 ("dated" if dt is not None else "undated catalogue")))


# ------------------------------------------------------------------ shard

def run_shard(key: str, inp: Inputs, sun_shift_days: float = 0.0, archives_on=("vlass", "ps1", "skymapper", "cat")):
    spec = load_shard(key)
    tracks = make_tracks(spec, sun_shift_days)
    rows, cands, budget = [], [], {}
    n_in = 0
    images = []
    if "vlass" in archives_on:
        try:
            images = vlass(inp, tracks, rows, cands, budget)
            n_in += len(images)
        except archives.ArchiveError as e:
            for name, _ in tracks:
                rows.append(dict(id=f"sum:{name}:vlass", kind="summary", track=name, archive="vlass", covered=False,
                                 note=f"archive error: {str(e)[:200]}"))
    for survey, window, fetch, parse in (
            ("ps1", PS1_WINDOW, archives.ps1_detections, parse_ps1),
            ("skymapper", SKYMAPPER_WINDOW, archives.skymapper_detections, parse_skymapper)):
        if survey not in archives_on:
            continue
        ra0, dec0, R = query_circle(tracks, *window)
        if (survey == "ps1" and dec0 < -31.0) or (survey == "skymapper" and dec0 > 16.0):
            for name, _ in tracks:
                rows.append(dict(id=f"sum:{name}:{survey}", kind="summary", track=name, archive=survey,
                                 covered=False, n_epochs=0, note="outside the survey's declination range"))
            continue
        try:
            raw = inp.get(survey, lambda: fetch(ra0, dec0, R / 3600.0))
        except archives.ArchiveError as e:
            for name, _ in tracks:
                rows.append(dict(id=f"sum:{name}:{survey}", kind="summary", track=name, archive=survey,
                                 covered=False, note=f"archive error: {str(e)[:200]}"))
            continue
        n_in += len(raw)
        det, bands = parse(raw)
        optical(survey, det, bands, tracks, rows, cands)
    if "cat" in archives_on:
        catalogues(inp, tracks, rows, images)
        n_in += sum(len(v) for k, v in inp.store.items() if k.startswith("cat:") and isinstance(v, list))
    return rows, cands, n_in, spec, budget


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.inputs.json.gz (+ .vlass.npz) saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--out", default="out")
    a = ap.parse_args(argv)
    t0, c0 = time.time(), time.process_time()
    inp = Inputs(Path(a.input) if a.input else None, a.shard)
    rows, cands, n_in, spec, budget = run_shard(a.shard, inp)
    if a.save_input and not a.input:
        inp.save(Path(a.save_input))
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="id")
    cl = [canonical.candidate(r["id"], float(r["n_nights"]), r["ra"], r["dec"],
                              float(rt.mjd_to_jyear(r["mjd"])) if r.get("mjd") else None, None,
                              track=r["track"], archive=r["archive"], z_au=r["z_au"], tau_yr=r["tau_yr"],
                              n_members=r["n_members"], span_arcsec=r["span_arcsec"], members=r["note"])
          for r in sorted(cands, key=lambda r: (-r["n_nights"], r["id"]))]
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/{a.shard}.*)" if a.input else "")
    ans = canonical.shard_answer(path, n_in, cl, release, runtime_s=time.time() - t0, packages=("numpy",))
    ans["summary"] = {"n_rows": len(rows),
                      "n_coverage_units": sum(r["kind"] == "coverage" and bool(r.get("covered")) for r in rows),
                      "n_on_track": sum(r["kind"] == "detection" for r in rows),
                      "n_stationary": sum(r.get("cls") == "stationary" for r in rows),
                      "n_single": sum(r.get("cls") in ("single_night", "single_epoch") for r in rows),
                      "n_links": len(cands)}
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {len(spec['components'])} track(s), {n_in} input rows, {len(rows)} output rows, "
          f"summary {json.dumps(ans['summary'])}, digest {ans['digest']}, wall {time.time() - t0:.1f} s, "
          f"cpu {time.process_time() - c0:.1f} s")
    if not a.input:
        print("fetch: " + json.dumps({**archives.STATS, **budget}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
