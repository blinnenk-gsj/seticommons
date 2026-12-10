"""Search for laser lines moving with Gaia DR4 planet candidates: planet-frame co-adds of archival ESO spectra.

One shard is one block of archival HARPS or ESPRESSO 1-D spectra (ESO phase-3 ADP products) of one host star from
gaiadr4.gaia_exoplanet_candidates whose companion has a full Gaia DR4 astrometric orbit. The orbit fixes the
companion's radial-velocity curve (up to its sign when the orbit is astrometric only). The pipeline

  1. puts every spectrum on one log-wavelength grid (barycentric frame) and divides out its continuum;
  2. measures each spectrum's velocity against the median spectrum, builds the stellar template in the star's frame
     and divides it out; removes the median residual in the topocentric frame (telluric and airglow residuals);
  3. shifts every residual spectrum into the companion's frame (both signs unless the sign is known) and co-adds
     them with inverse-variance weights and a matched filter for an unresolved line (the instrument's resolution);
  4. sets the detection threshold from control co-adds: the same spectra with the companion velocities shuffled
     among the epochs (K_CTRL permutations); threshold = the 99.99th percentile of the control maxima (Gumbel fit);
  5. flags every peak above threshold and classes it automatically (single night, stellar frame, telluric frame);
     peaks with no automatic explanation are candidates for one independent vetter;
  6. writes the canonical CSV: per 1-nm bin of companion-frame wavelength, the largest S/N in each frame and the
     line-amplitude and isotropic-power upper limits.

The exact test and every constant are pre-registered in preregistration.md.

Usage (from this folder):
    python search.py --shard KEY                       # live: downloads the shard's spectra from the ESO portal
    python search.py --shard KEY --save-input cache    # also keep the FITS files for offline reruns
    python search.py --shard KEY --input cache         # offline, from the saved FITS files
Writes out/<shard>.csv (canonical output) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import warnings

import numpy as np

warnings.filterwarnings("ignore", message="All-NaN slice encountered")
warnings.filterwarnings("ignore", message="Mean of empty slice")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import archives   # noqa: E402
import orbit   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
C_KMS = 299792.458
LNL_STEP = 2.0e-6                  # log-wavelength pixel: 0.5996 km/s
BAND = {"HARPS": (3900.0, 6850.0), "ESPRESSO": (3850.0, 7850.0)}    # Angstrom (air, barycentric)
RESOLUTION = {"HARPS": 115000.0, "ESPRESSO": 140000.0}
SNR_MIN = 10.0                     # header SNR of a usable spectrum
SIGMA_V_MAX = 15.0                 # km/s: spectra whose companion velocity is more uncertain are not used
FINITE_MIN = 0.9                   # fraction of finite flux pixels inside the band
CONT_BIN = 400                     # pixels per continuum bin (90th percentile)
CONT_PCT = 90.0
CCF_HALF = 60                      # pixels searched for each spectrum's velocity (+-36 km/s)
NOISE_BIN = 500                    # pixels per bin of the robust noise estimate
TEMPLATE_MIN = 0.1                 # stellar template below this (deep line cores) is not searched
WINSOR = 8.0                       # residuals are capped at +-8 sigma (cosmic rays, hot pixels)
TEL_MASK_DEPTH = 0.01              # topocentric median residual deeper than 1% is masked (telluric/airglow lines)
TEL_MASK_PAD = 3                   # pixels masked on each side of such a feature
HP_BIN = 120                       # pixels (72 km/s): residuals minus their binned median (high-pass)
N_PCA = 4                          # principal components of the topocentric residuals removed (variable tellurics)
TEL_PCA_DEPTH = 0.002              # ... only on pixels where the median topocentric residual exceeds 0.2% and
TEL_PCA_NSIG = 3.0                 # ... 3 robust sigma of that median (+-3 px)
PCA_CLIP = 5.0                     # ... with each pixel clipped at +-5 robust sigma before the fit
SELF_INJ_LINES = 50                # lines injected per shard to measure the amplitude response
SELF_INJ_SNR = 3.0                 # their amplitude: 3 x the formal threshold amplitude
PAD = 1200                         # pixels of zero padding (shifts up to +-720 km/s)
COVER_MIN = 0.8                    # a co-add pixel is searched if at least 80% of the spectra cover it
K_CTRL = 1000                      # shuffled-velocity control co-adds
P_FALSE = 1e-4                     # threshold: 99.99th percentile of the control maxima (Gumbel fit)
SIGN_Z = 5.0                       # spectra decide the orbit's sign if the reflex slope is >= 5 sigma from zero
PEAK_SEP = 8                       # pixels between distinct peaks
NIGHT_SHARE_MAX = 0.5              # a peak with more than half its signal from one night is "single_night"
LEAK_FWHM = 3.0                    # stellar/telluric leak windows are widened by 3 line widths
LEAK_RATIO = 0.8                   # ... and a peak is flagged when the star or sky frame holds >= 0.8 of its z there
BIN_NM = 1.0                       # canonical output: one row per 1 nm of companion-frame wavelength
VEGA_FLAMBDA_V = 3.63e-11          # W m^-2 nm^-1 for V = 0 at 550 nm
PC_M = 3.0857e16

DATA_RELEASE = ("Gaia DR4 (2026-12-02): gaia_exoplanet_candidates, gaia_source, nss_two_body_orbit, nss_masses "
                "(ESA Gaia archive TAP); ESO archive phase-3 HARPS/ESPRESSO 1-D spectra (dataportal.eso.org)")
OUT_COLUMNS = ["bin", "lam_lo_a", "lam_hi_a", "n_pix", "z_max_plus", "z_max_minus", "z_max_star", "z_max_topo",
               "amp_lim_median", "ew_lim_ma", "p_lim_w"]


# ------------------------------------------------------------------ grid and spectra

def make_grid(instrument: str, band=None) -> np.ndarray:
    """The log-wavelength grid of an instrument's searched band (band overrides it: used by the offline tests)."""
    lo, hi = band or BAND[instrument]
    n = int(math.floor(math.log(hi / lo) / LNL_STEP)) + 1
    return math.log(lo) + LNL_STEP * np.arange(n)


def reduce_spectrum(raw: bytes, lngrid: np.ndarray, dp_id: str) -> dict:
    """One ESO ADP spectrum on the log grid, with its header numbers and a reason if it is unusable."""
    s = archives.read_adp(raw)
    h = s["header"]
    bjd, berv = archives.header_bjd_berv(h)
    snr = h.get("SNR")
    flux = np.interp(lngrid, np.log(s["wave"]), s["flux"].astype(float), left=np.nan, right=np.nan)
    finite = np.isfinite(flux)
    reason = None
    if bjd is None or berv is None:
        reason = "no BJD/BERV in header"
    elif str(h.get("SPECSYS", "BARYCENT")).upper() != "BARYCENT":
        reason = f"SPECSYS {h.get('SPECSYS')}"
    elif not isinstance(snr, (int, float)) or snr < SNR_MIN:
        reason = f"SNR {snr} < {SNR_MIN}"
    elif finite.mean() < FINITE_MIN:
        reason = f"only {finite.mean():.2f} of the band finite"
    return {"dp_id": dp_id, "flux": flux.astype(np.float32), "bjd": bjd, "berv": berv, "snr": snr,
            "object": h.get("OBJECT"), "reason": reason}


def continuum_normalise(flux: np.ndarray) -> np.ndarray:
    n = len(flux)
    nb = n // CONT_BIN
    x = np.arange(n)
    f = flux[: nb * CONT_BIN].reshape(nb, CONT_BIN)
    with np.errstate(all="ignore"):
        lev = np.nanpercentile(f, CONT_PCT, axis=1)
    cen = (np.arange(nb) + 0.5) * CONT_BIN
    ok = np.isfinite(lev) & (lev > 0)
    if ok.sum() < 3:
        return np.full(n, np.nan, np.float32)
    cont = np.interp(x, cen[ok], lev[ok])
    return (flux / cont).astype(np.float32)


def shift_interp(y: np.ndarray, d: float) -> np.ndarray:
    """y evaluated at pixel x + d (linear interpolation; NaN outside)."""
    x = np.arange(len(y), dtype=float)
    ok = np.isfinite(y)
    out = np.interp(x + d, x[ok], y[ok], left=np.nan, right=np.nan)
    # keep gaps: a value whose nearest source pixel is NaN stays NaN
    src = np.clip(np.rint(x + d).astype(int), 0, len(y) - 1)
    out[~ok[src]] = np.nan
    return out.astype(np.float32)


def ccf_shift(a: np.ndarray, t: np.ndarray, half: int = CCF_HALF) -> tuple[float, bool]:
    """Pixel shift d maximising sum (1 - a(x)) (1 - t(x - d)) (a in the barycentric frame, t the template in the star
    frame); parabolic refinement. Returns (d, at_edge)."""
    A = np.nan_to_num(1.0 - a, nan=0.0).astype(np.float64)
    T = np.nan_to_num(1.0 - t, nan=0.0).astype(np.float64)
    n = len(A)
    lags = np.arange(-half, half + 1)
    c = np.empty(len(lags))
    for i, d in enumerate(lags):
        if d >= 0:
            c[i] = A[d:] @ T[: n - d]
        else:
            c[i] = A[: n + d] @ T[-d:]
    k = int(np.argmax(c))
    if 0 < k < len(c) - 1:
        den = c[k - 1] - 2 * c[k] + c[k + 1]
        frac = 0.5 * (c[k - 1] - c[k + 1]) / den if den != 0 else 0.0
    else:
        frac = 0.0
    return float(lags[k] + frac), k in (0, len(c) - 1)


def pca_model(X: np.ndarray, k: int, sel: np.ndarray) -> np.ndarray:
    """Rank-k model of X (n spectra x pixels; NaN = no data) on the selected (telluric) pixels only, from its first
    k principal components. Each pixel is scaled by its robust scatter across spectra and clipped at +-PCA_CLIP,
    so that a single strong feature (a cosmic ray, or a line moving with the companion) cannot make its own
    component. NaN pixels count as 0; the model is 0 outside sel."""
    out = np.zeros(X.shape, np.float32)
    if k <= 0 or sel.sum() < 10 * k:
        return out
    Xs = X[:, sel]
    Y = np.nan_to_num(Xs, nan=0.0).astype(np.float64)
    with np.errstate(all="ignore"):
        sc = 1.4826 * np.nanmedian(np.abs(Xs - np.nanmedian(Xs, axis=0)), axis=0)
    good = np.isfinite(sc) & (sc > 0)
    sc = np.where(good, sc, 1.0)
    Yn = np.clip(Y / sc, -PCA_CLIP, PCA_CLIP) * good
    vals, vecs = np.linalg.eigh(Yn @ Yn.T)      # n x n
    U = vecs[:, ::-1][:, :k]                    # leading temporal modes
    out[:, sel] = ((U @ (U.T @ Yn)) * sc * good).astype(np.float32)
    return out


def binned_median(y: np.ndarray, nbin: int) -> np.ndarray:
    """Median of y in bins of nbin pixels, linearly interpolated back to every pixel (NaN-aware)."""
    n = len(y)
    nb = max(1, n // nbin)
    f = y[: nb * nbin].reshape(nb, nbin)
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med = np.nanmedian(f, axis=1)
    cen = (np.arange(nb) + 0.5) * nbin
    ok = np.isfinite(med)
    if ok.sum() == 0:
        return np.zeros(n, np.float32)
    return np.interp(np.arange(n), cen[ok], med[ok]).astype(np.float32)


def robust_sigma(y: np.ndarray, nbin: int = NOISE_BIN) -> np.ndarray:
    n = len(y)
    nb = max(1, n // nbin)
    f = y[: nb * nbin].reshape(nb, nbin)
    with np.errstate(all="ignore"):
        med = np.nanmedian(f, axis=1)
        s = 1.4826 * np.nanmedian(np.abs(f - med[:, None]), axis=1)
    cen = (np.arange(nb) + 0.5) * nbin
    ok = np.isfinite(s) & (s > 0)
    if ok.sum() == 0:
        return np.full(n, np.nan)
    return np.interp(np.arange(n), cen[ok], s[ok])


def line_sigma_px(instrument: str) -> float:
    return (C_KMS / RESOLUTION[instrument]) / 2.3548 / (C_KMS * LNL_STEP)


def line_kernel(instrument: str, sigma_v_kms: float = 0.0) -> np.ndarray:
    """Expected profile of a unit-amplitude unresolved line (FWHM = c / R) whose position in the co-add frame is
    uncertain by sigma_v (km/s, Gaussian): a Gaussian of width sqrt(sig_inst^2 + sig_v^2) and peak
    sig_inst / sqrt(sig_inst^2 + sig_v^2). This is the matched filter for that spectrum."""
    si = line_sigma_px(instrument)
    st = math.hypot(si, sigma_v_kms / (C_KMS * LNL_STEP))
    h = int(math.ceil(4 * st))
    x = np.arange(-h, h + 1)
    return (si / st) * np.exp(-0.5 * (x / st) ** 2)


# ------------------------------------------------------------------ the analysis of one shard

def prepare(spectra: list[dict], instrument: str, sigma_v: np.ndarray, inject: dict | None = None,
            band=None) -> dict:
    """Steps 1-2: normalised spectra, velocities, stellar and telluric templates, weighted residuals.
    inject = {"lam": rest wavelengths (A), "amp": amplitudes (relative to continuum), "v": velocities per spectrum
    (km/s)} (or "vs": one velocity curve per line) adds unresolved emission lines to the normalised spectra first (completeness.py)."""
    lngrid = make_grid(instrument, band)
    n_pix = len(lngrid)
    N = np.stack([continuum_normalise(s["flux"]) for s in spectra])
    if inject is not None and "add" in inject:
        N += np.stack(inject["add"])
    elif inject is not None:
        sig = line_sigma_px(instrument)
        x = np.arange(n_pix)
        for j in range(len(spectra)):
            for i_l, (lam, amp) in enumerate(zip(inject["lam"], inject["amp"])):
                vj = inject["vs"][i_l][j] if "vs" in inject else inject["v"][j]     # per-line or shared curve
                x0 = (math.log(lam) - lngrid[0]) / LNL_STEP + vj / (C_KMS * LNL_STEP)
                a, b = int(max(0, x0 - 6 * sig)), int(min(n_pix, x0 + 6 * sig + 1))
                N[j, a:b] += (amp * np.exp(-0.5 * ((x[a:b] - x0) / sig) ** 2)).astype(np.float32)
    # stellar template in the star's frame, two passes of velocity measurement
    with np.errstate(all="ignore"):
        T = np.nanmedian(N, axis=0)
    d = np.zeros(len(spectra))
    edge = np.zeros(len(spectra), bool)
    for _ in range(2):
        for j in range(len(spectra)):
            d[j], edge[j] = ccf_shift(N[j], T)
        d -= np.median(d)
        S = np.stack([shift_interp(N[j], d[j]) for j in range(len(spectra))])
        with np.errstate(all="ignore"):
            T = np.nanmedian(S, axis=0)
        del S
    Tj = np.stack([shift_interp(T, -d[j]) for j in range(len(spectra))])
    with np.errstate(all="ignore"):
        R = N / Tj - 1.0
    R[~(Tj >= TEMPLATE_MIN)] = np.nan
    del N
    # topocentric frame: the median residual there (telluric and airglow) is removed
    e = np.array([s["berv"] for s in spectra]) / (C_KMS * LNL_STEP)
    Rt = np.stack([shift_interp(R[j], e[j]) for j in range(len(spectra))])
    with np.errstate(all="ignore"):
        tel = np.nanmedian(Rt, axis=0)
    tel = np.nan_to_num(tel, nan=0.0)
    topo_raw = Rt   # star-subtracted residuals in the topocentric frame, before the telluric median is removed
    # strong telluric/airglow features (|median topocentric residual| above TEL_MASK_DEPTH or 5 robust sigma) are
    # masked in every spectrum, +-TEL_MASK_PAD pixels
    tel_cut = max(TEL_MASK_DEPTH, 5 * 1.4826 * float(np.median(np.abs(tel - np.median(tel)))))
    tmask = np.abs(tel) > tel_cut
    tmask = np.convolve(tmask.astype(float), np.ones(2 * TEL_MASK_PAD + 1), mode="same") > 0
    # variable telluric lines (water vapour changes from night to night): the first N_PCA principal components of
    # the median-subtracted topocentric residuals (in noise units) are modelled and removed
    tel_sig = 1.4826 * float(np.median(np.abs(tel - np.median(tel))))
    psel = np.abs(tel) > max(TEL_PCA_DEPTH, TEL_PCA_NSIG * tel_sig)
    psel = np.convolve(psel.astype(float), np.ones(2 * TEL_MASK_PAD + 1), mode="same") > 0
    model = pca_model(Rt - tel[None, :], N_PCA, psel)
    for j in range(len(spectra)):
        R[j] -= shift_interp(tel + model[j], -e[j])
        R[j][shift_interp(tmask.astype(np.float32), -e[j]) != 0] = np.nan
        R[j] -= binned_median(R[j], HP_BIN)        # high-pass: remove continuum-scale residual structure
    del model
    # noise: robust local scatter of r*sqrt(T), photon-noise scaling with the template depth
    sigma = np.empty_like(R)
    for j in range(len(spectra)):
        sq = np.sqrt(np.clip(Tj[j], TEMPLATE_MIN, None))
        sigma[j] = (robust_sigma(R[j] * sq) / sq).astype(np.float32)
    ok = np.isfinite(R) & np.isfinite(sigma) & (sigma > 0)
    Z = np.where(ok, R / np.where(ok, sigma, 1.0), 0.0)
    Z = np.clip(Z, -WINSOR, WINSOR).astype(np.float32)
    n_winsor = int((np.abs(np.where(ok, R / np.where(ok, sigma, 1.0), 0.0)) > WINSOR).sum())
    w = np.where(ok, 1.0 / np.where(ok, sigma, 1.0) ** 2, 0.0).astype(np.float32)
    u = (Z * np.sqrt(w)).astype(np.float32)            # = winsorised r / sigma^2
    del Tj
    # telluric check: star-subtracted residuals in the topocentric frame, before the telluric median is removed
    okt = np.isfinite(topo_raw)
    st = np.stack([shift_interp(sigma[j], e[j]) for j in range(len(spectra))])
    okt &= np.isfinite(st) & (st > 0)
    ut = np.where(okt, np.clip(topo_raw / np.where(okt, st, 1.0), -WINSOR, WINSOR) / np.where(okt, st, 1.0),
                  0.0).astype(np.float32)
    wt = np.where(okt, 1.0 / np.where(okt, st, 1.0) ** 2, 0.0).astype(np.float32)
    del topo_raw, st, Rt
    g0 = line_kernel(instrument)
    out = {"lngrid": lngrid, "d_star": d, "v_star_meas": d * C_KMS * LNL_STEP, "ccf_edge": edge, "e_topo": e,
           "n_winsor": n_winsor, "template": T, "c": _pad(ok.astype(np.float32))}
    # matched-filtered numerators and denominators, per spectrum: plain kernel (stellar frame), broadened kernel
    # (companion frame, the spectrum's own velocity uncertainty), plain kernel in the topocentric frame
    out["num0"], out["den0"] = _filtered(u, w, [g0] * len(spectra))
    # the companion frame uses residuals minus their weighted mean in the star's frame: anything static in the
    # star's frame (template mismatch, stellar line residuals) then adds up to exactly zero there
    us = np.stack([shift_interp(u[j], d[j]) for j in range(len(spectra))])
    ws = np.stack([shift_interp(w[j], d[j]) for j in range(len(spectra))])
    with np.errstate(all="ignore"):
        mean = np.nansum(np.nan_to_num(us), axis=0) / np.nansum(np.nan_to_num(ws), axis=0)
    mean = np.nan_to_num(mean, nan=0.0, posinf=0.0, neginf=0.0)
    del us, ws
    u_ms = np.stack([u[j] - w[j] * np.nan_to_num(shift_interp(mean.astype(np.float32), -d[j])) for j in range(len(spectra))])
    out["num"], out["den"] = _filtered(u_ms, w, [line_kernel(instrument, sv) for sv in sigma_v])
    out["numt"], out["dent"] = _filtered(ut, wt, [g0] * len(spectra))
    del ut, wt
    return out


def _pad(a: np.ndarray) -> np.ndarray:
    return np.pad(a.astype(np.float32), ((0, 0), (PAD, PAD)))


def _filtered(u: np.ndarray, w: np.ndarray, kernels: list) -> tuple[np.ndarray, np.ndarray]:
    num = np.stack([np.convolve(u[j], kernels[j], mode="same").astype(np.float32) for j in range(len(u))])
    den = np.stack([np.convolve(w[j], kernels[j] ** 2, mode="same").astype(np.float32) for j in range(len(u))])
    return _pad(num), _pad(den)


def coadd(P: dict, shifts_px: np.ndarray, which: str = "") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Co-add with integer pixel shifts: frame pixel x takes spectrum j's pixel x + k_j. which = "" (companion
    frame, broadened kernels), "0" (plain kernel) or "t" (topocentric residuals). Returns (z, amplitude sigma,
    coverage fraction) of the matched-filter line statistic."""
    fn, fd, c = P["num" + which], P["den" + which], P["c"]
    n_pix = fn.shape[1] - 2 * PAD
    num = np.zeros(n_pix, np.float32)
    den = np.zeros(n_pix, np.float32)
    C = np.zeros(n_pix, np.float32)
    for j, k in enumerate(shifts_px):
        a = PAD + int(k)
        num += fn[j, a:a + n_pix]
        den += fd[j, a:a + n_pix]
        C += c[j, a:a + n_pix]
    with np.errstate(all="ignore"):
        z = np.where(den > 0, num / np.sqrt(den), 0.0)
        sa = np.where(den > 0, 1.0 / np.sqrt(den), np.inf)
    return z, sa, C / len(shifts_px)


def to_px(v_kms) -> np.ndarray:
    k = np.rint(np.asarray(v_kms, float) / (C_KMS * LNL_STEP)).astype(int)
    if np.any(np.abs(k) >= PAD):
        raise ValueError("velocity shift larger than the padding")
    return k


def gumbel_threshold(maxima: np.ndarray, p: float = P_FALSE) -> tuple[float, float, float]:
    m = np.asarray(maxima, float)
    beta = m.std(ddof=1) * math.sqrt(6) / math.pi
    mu = m.mean() - 0.5772156649 * beta
    return float(mu - beta * math.log(-math.log(1 - p))), float(mu), float(beta)


def find_peaks(z: np.ndarray, mask: np.ndarray, thr: float) -> list[int]:
    zz = np.where(mask, z, -np.inf)
    idx = np.nonzero(zz > thr)[0]
    peaks = []
    for i in idx[np.argsort(-zz[idx], kind="stable")]:
        if all(abs(i - p) > PEAK_SEP for p in peaks):
            peaks.append(int(i))
    return sorted(peaks)


def analyse(spectra: list[dict], spec: dict, inject: dict | None = None, n_ctrl: int = K_CTRL,
            threshold: float | None = None, seed: int = 0) -> dict:
    """The whole test on one shard's usable spectra. With threshold given, the controls are skipped (used by
    completeness.py, which takes the threshold from the real run)."""
    ins = spec["instrument"]
    t = orbit.bjd_to_tdays([s["bjd"] for s in spectra])
    pred = orbit.predict(spec["orbit"], t, seed=orbit.seed_of(spec["source_id"]))
    gamma = spec.get("radial_velocity") or 0.0
    P = prepare(spectra, ins, pred["sigma_v_comp"], inject, spec.get("band"))
    n = len(spectra)
    # sign of the orbit: known for AstroSpectroSB1; otherwise decided by the spectra if the reflex is seen
    vs = pred["v_star"]
    vm = P["v_star_meas"]
    X = np.vstack([np.ones(n), vs]).T
    coef, *_ = np.linalg.lstsq(X, vm, rcond=None)
    resid = vm - X @ coef
    s2 = float(resid @ resid) / max(n - 2, 1)
    cov = s2 * np.linalg.pinv(X.T @ X)
    slope_z = float(coef[1] / math.sqrt(cov[1, 1])) if cov[1, 1] > 0 and np.ptp(vs) > 0 else 0.0
    if spec["orbit"]["solution_type"] == "AstroSpectroSB1":
        signs, sign_basis = [1], "AstroSpectroSB1"
    elif abs(slope_z) >= SIGN_Z:
        signs, sign_basis = [1 if slope_z > 0 else -1], "spectra"
    else:
        signs, sign_basis = [1, -1], "both"
    vc = pred["v_comp"]
    frames = {s: to_px(gamma + s * vc) for s in (1, -1)}
    res = {}
    for s in (1, -1):
        res[s] = coadd(P, frames[s])
    z_star, _, _ = coadd(P, to_px(gamma + vm), which="0")
    z_topo, _, _ = coadd(P, np.zeros(n, int), which="t")
    lam = np.exp(P["lngrid"])
    # threshold from shuffled-velocity controls (max over the tested signs and the searched pixels)
    mask_cov = {s: res[s][2] >= COVER_MIN for s in (1, -1)}
    ctrl_max = []
    if threshold is None:
        rng = np.random.default_rng(seed)
        for _ in range(n_ctrl):
            perm = rng.permutation(n)
            m = -np.inf
            for s in signs:
                zc, _, cc = coadd(P, to_px(gamma + s * vc[perm]))
                m = max(m, float(np.max(np.where(cc >= COVER_MIN, zc, -np.inf))))
            ctrl_max.append(m)
        thr, mu, beta = gumbel_threshold(ctrl_max)
    else:
        thr, mu, beta = float(threshold), None, None
    # peaks in the companion frame(s)
    fwhm_px = (C_KMS / RESOLUTION[ins]) / (C_KMS * LNL_STEP)
    nights = np.floor(np.array([sp["bjd"] for sp in spectra]) - 0.3).astype(int)
    kmax = int(np.max(np.abs(vc)) / (C_KMS * LNL_STEP) + LEAK_FWHM * fwhm_px) + 1
    peaks = []
    for s in signs:
        z, sa, cov_ = res[s]
        for i in find_peaks(z, mask_cov[s], thr):
            # share of the matched-filter signal from each night
            contrib = np.array([float(P["num"][j, PAD + int(k) + i]) for j, k in enumerate(frames[s])])
            tot = contrib.sum()
            share = max((contrib[nights == q].sum() for q in np.unique(nights)), default=0.0) / tot if tot > 0 else 1.0
            lo, hi = max(0, i - kmax), min(len(z), i + kmax + 1)
            star_leak = float(np.max(z_star[lo:hi]))
            # topocentric positions of this line in each spectrum, +-3 line widths
            tpos = i + frames[s] - np.rint(P["e_topo"]).astype(int)
            wl = int(LEAK_FWHM * fwhm_px) + 1
            topo_leak = float(max(np.max(z_topo[max(0, q - wl):q + wl + 1]) for q in tpos))
            flags = []
            if share > NIGHT_SHARE_MAX:
                flags.append("single_night")
            if star_leak >= thr and star_leak >= LEAK_RATIO * z[i]:
                flags.append("stellar_frame")
            if topo_leak >= thr and topo_leak >= LEAK_RATIO * z[i]:
                flags.append("telluric_frame")
            amp = float(z[i] * sa[i])
            peaks.append({"pixel": i, "sign": s, "lam_a": float(lam[i]), "z": float(z[i]), "amp": amp,
                          "ew_ma": amp * lam[i] / RESOLUTION[ins] * 1.0645 * 1000,
                          "night_share": share, "star_leak_z": star_leak, "topo_leak_z": topo_leak,
                          "z_other_sign": float(res[-s][0][i]), "flags": flags,
                          "class": "candidate" if not flags else flags[0]})
    response = None
    if threshold is None:      # a real run: measure the amplitude response with injected lines
        response = self_injection(spectra, spec, signs, thr, res[signs[0]][1], seed)
    return {"response": response, "P": P, "pred": pred, "signs": signs, "sign_basis": sign_basis,
            "slope_z": slope_z, "res": res,
            "z_star": z_star, "z_topo": z_topo, "lam": lam, "threshold": thr, "gumbel_mu": mu, "gumbel_beta": beta,
            "ctrl_max": ctrl_max, "peaks": peaks, "mask": mask_cov, "gamma": gamma}


def self_injection(spectra: list[dict], spec: dict, signs: list, thr: float, sa: np.ndarray, seed: int) -> dict:
    """Amplitude response of the whole pipeline: SELF_INJ_LINES unresolved lines at random rest wavelengths, each
    moving with its own Monte Carlo draw of the orbit (and a random tested sign), with amplitude SELF_INJ_SNR x the
    threshold amplitude. Response = median of measured/injected amplitude (the largest matched-filter amplitude
    within 2 line widths of the injected wavelength, in the injected sign's frame). Limits are divided by it."""
    ins = spec["instrument"]
    rng = np.random.default_rng(seed + 1)
    lngrid = make_grid(ins, spec.get("band"))
    width = math.exp(lngrid[-1]) - math.exp(lngrid[0])
    margin, sep = min(25.0, 0.1 * width), min(30.0, 0.1 * width)    # narrower only for the small test band
    lo, hi = math.exp(lngrid[0]) + margin, math.exp(lngrid[-1]) - margin
    lams = []
    for _ in range(20000):
        if len(lams) == SELF_INJ_LINES:
            break
        x = float(rng.uniform(lo, hi))
        if all(abs(x - y) >= sep for y in lams):
            lams.append(x)
    t = orbit.bjd_to_tdays([s["bjd"] for s in spectra])
    d = orbit.orbit_draws(spec["orbit"], seed=orbit.seed_of(spec["source_id"]))
    vdraw = orbit.velocities(np.asarray(t)[None, :], d)["v_comp"]
    gamma = spec.get("radial_velocity") or 0.0
    draws = rng.integers(1, vdraw.shape[0], size=len(lams))
    sgn = rng.choice(signs, size=len(lams))
    pix = [(math.log(x) - lngrid[0]) / LNL_STEP for x in lams]
    amp0 = float(SELF_INJ_SNR * thr * np.median(sa[np.isfinite(sa)]))
    # one injection pass per line would be exact; lines are 30 A apart, so all go in together, each with its own
    # velocities: prepare() takes one velocity curve per call, so lines are grouped by (draw, sign) pairs
    P = prepare_multi(spectra, ins, spec, lams, amp0, [gamma + sg * vdraw[k] for k, sg in zip(draws, sgn)])
    pred = orbit.predict(spec["orbit"], t, seed=orbit.seed_of(spec["source_id"]))
    fwhm_px = (C_KMS / RESOLUTION[ins]) / (C_KMS * LNL_STEP)
    ratios = []
    for x0, sg in zip(pix, sgn):
        z, sa_, cov = coadd(P, to_px(gamma + sg * pred["v_comp"]))
        a, b = int(x0 - 2 * fwhm_px), int(x0 + 2 * fwhm_px) + 1
        if cov[int(x0)] < COVER_MIN:
            continue
        ratios.append(float(np.max(z[a:b] * sa_[a:b])) / amp0)
    return {"lines": len(ratios), "amp": amp0, "response": float(np.median(ratios)) if ratios else None}


def prepare_multi(spectra, ins, spec, lams, amp, vels):
    """prepare() with several injected lines, each with its own velocity curve."""
    sig = line_sigma_px(ins)
    lngrid = make_grid(ins, spec.get("band"))
    x = np.arange(len(lngrid))
    inj = []
    for s_i, sp in enumerate(spectra):
        add = np.zeros(len(lngrid), np.float32)
        for lam, v in zip(lams, vels):
            x0 = (math.log(lam) - lngrid[0]) / LNL_STEP + v[s_i] / (C_KMS * LNL_STEP)
            a, b = int(max(0, x0 - 6 * sig)), int(min(len(x), x0 + 6 * sig + 1))
            add[a:b] += (amp * np.exp(-0.5 * ((x[a:b] - x0) / sig) ** 2)).astype(np.float32)
        inj.append(add)
    pred = orbit.predict(spec["orbit"], orbit.bjd_to_tdays([s["bjd"] for s in spectra]),
                         seed=orbit.seed_of(spec["source_id"]))
    return prepare(spectra, ins, pred["sigma_v_comp"], {"add": inj}, spec.get("band"))


# ------------------------------------------------------------------ limits and output

def continuum_flux(spec: dict, lam_a: np.ndarray) -> np.ndarray:
    """Stellar continuum flux density at Earth (W m^-2 nm^-1) from Gaia G and BP-RP (G-V relation of Riello et
    al. 2021) with a blackbody shape at teff (5500 K if unknown)."""
    G, c = spec.get("phot_g_mean_mag"), spec.get("bp_rp")
    if G is None:
        return np.full(len(lam_a), np.nan)
    c = 0.8 if c is None else c
    gv = -0.02704 + 0.01424 * c - 0.2156 * c ** 2 + 0.01426 * c ** 3
    V = G - gv
    teff = spec.get("teff") or 5500.0
    lam_m = lam_a * 1e-10

    def bb(x):
        return 1.0 / (x ** 5 * (np.exp(1.4388e-2 / (x * teff)) - 1.0))
    return VEGA_FLAMBDA_V * 10 ** (-0.4 * V) * bb(lam_m) / bb(550e-9)


def output_rows(A: dict, spec: dict) -> list[dict]:
    lam = A["lam"]
    ins = spec["instrument"]
    fwhm_nm = lam / 10.0 / RESOLUTION[ins]
    edges = np.arange(math.floor(lam[0] / 10.0), math.ceil(lam[-1] / 10.0) + BIN_NM, BIN_NM)
    b = np.digitize(lam / 10.0, edges) - 1
    s0 = A["signs"][0]
    z0, sa0, _ = A["res"][s0]
    mask = A["mask"][s0]
    resp = (A.get("response") or {}).get("response") or 1.0
    amp_lim = A["threshold"] * sa0 / max(resp, 1e-3)
    fcont = continuum_flux(spec, lam)
    d_m = 1000.0 / spec["parallax"] * PC_M if spec.get("parallax") else np.nan
    p_lim = amp_lim * fcont * fwhm_nm * 1.0645 * 4 * math.pi * d_m ** 2
    rows = []
    for k in range(len(edges) - 1):
        sel = b == k
        if not sel.any():
            continue
        m = sel & mask

        def zmax(z, ok=True):
            return float(np.max(z[m])) if (ok and m.any()) else None
        rows.append({"bin": k, "lam_lo_a": float(edges[k] * 10), "lam_hi_a": float(edges[k + 1] * 10),
                     "n_pix": int(m.sum()),
                     "z_max_plus": zmax(A["res"][1][0], 1 in A["signs"]),
                     "z_max_minus": zmax(A["res"][-1][0], -1 in A["signs"]),
                     "z_max_star": zmax(A["z_star"]), "z_max_topo": zmax(A["z_topo"]),
                     "amp_lim_median": float(np.median(amp_lim[m])) if m.any() else None,
                     "ew_lim_ma": float(np.median((amp_lim * fwhm_nm * 10 * 1.0645 * 1000)[m])) if m.any() else None,
                     "p_lim_w": float(np.median(p_lim[m])) if m.any() and np.isfinite(d_m) else None})
    return rows


# ------------------------------------------------------------------ shard I/O

def peak_rss_mb() -> float | None:
    """Peak resident memory of this process (for the cost report only; not part of the canonical output)."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 1e6 if sys.platform == "darwin" else r / 1e3
    except ImportError:   # Windows: not measured (the client's safety scan blocks ctypes)
        return None


def shard_spec(key: str, path=None) -> dict:
    """The spec of a shard from shards.json (the pinned shard table)."""
    p = Path(path or HERE / "shards.json")
    table = json.loads(p.read_text(encoding="utf-8"))
    if key not in table:
        raise KeyError(f"shard '{key}' is not in {p}")
    return table[key]


def load_spectra(spec: dict, folder: Path | None, save: Path | None, threads: int = 4) -> tuple[list[dict], dict]:
    lngrid = make_grid(spec["instrument"], spec.get("band"))
    info = {"downloaded_bytes": 0}

    def one(dp):
        if folder is not None:
            raw = (Path(folder) / archives.cache_name(dp)).read_bytes()
        else:
            raw = archives.fetch_spectrum(dp, save)
            info["downloaded_bytes"] += len(raw)
        return reduce_spectrum(raw, lngrid, dp)
    with ThreadPoolExecutor(max_workers=1 if folder else threads) as ex:
        spectra = list(ex.map(one, spec["spectra"]))
    return spectra, info


def select_usable(spec: dict, spectra: list[dict]) -> list[dict]:
    """The spectra that pass the quality cuts and whose companion velocity is known to SIGMA_V_MAX at their own
    epoch, in time order (sets s["reason"] on the others)."""
    usable = sorted((s for s in spectra if s["reason"] is None), key=lambda s: (s["bjd"], s["dp_id"]))
    if usable:
        sv = orbit.predict(spec["orbit"], orbit.bjd_to_tdays([s["bjd"] for s in usable]),
                           seed=orbit.seed_of(spec["source_id"]))["sigma_v_comp"]
        for s, x in zip(usable, sv):
            if x > SIGMA_V_MAX:
                s["reason"] = f"companion velocity uncertain by {x:.1f} km/s"
    return [s for s in usable if s["reason"] is None]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with the shard's <dp_id>.fits files (saved by --save-input)")
    ap.add_argument("--save-input", help="also save the downloaded FITS files to this folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=4, help="parallel downloads from the ESO portal")
    ap.add_argument("--shards-file", default=str(HERE / "shards.json"))
    a = ap.parse_args(argv)
    t0, c0 = time.time(), time.process_time()
    spec = shard_spec(a.shard, a.shards_file)
    spectra, info = load_spectra(spec, Path(a.input) if a.input else None,
                                 Path(a.save_input) if a.save_input else None, a.threads)
    t_load = time.time() - t0
    usable = select_usable(spec, spectra)
    if len(usable) < 10:
        raise SystemExit(f"{a.shard}: only {len(usable)} usable spectra")
    A = analyse(usable, spec, seed=orbit.seed_of(a.shard))
    rows = output_rows(A, spec)
    out = Path(a.out)
    path = out / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="bin")
    cands = [p for p in A["peaks"] if p["class"] == "candidate"]
    cands.sort(key=lambda p: (-p["z"], p["pixel"], p["sign"]))
    ans_c = [canonical.candidate(
        f"{spec['source_id']}:{p['lam_a']:.3f}:{'+' if p['sign'] > 0 else '-'}", p["z"], spec["ra"], spec["dec"],
        2017.5, f"gaia_dr4:{spec['source_id']}", lam_rest_air_a=p["lam_a"], sign=p["sign"],
        amp=p["amp"], ew_ma=p["ew_ma"], night_share=p["night_share"], z_other_sign=p["z_other_sign"],
        star_leak_z=p["star_leak_z"], topo_leak_z=p["topo_leak_z"], threshold=A["threshold"],
        host=spec.get("known_system") or spec.get("gaia_candidate_id"), shard=a.shard) for p in cands]
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/)" if a.input else "")
    ans = canonical.shard_answer(path, len(usable), ans_c, release, runtime_s=time.time() - t0, packages=("numpy",))
    classes = {}
    for p in A["peaks"]:
        classes[p["class"]] = classes.get(p["class"], 0) + 1
    ans["summary"] = {"n_spectra_listed": len(spectra), "n_spectra_used": len(usable),
                      "threshold_z": round(A["threshold"], 4), "n_peaks": len(A["peaks"]),
                      "response": round(A["response"]["response"], 4) if A["response"]["response"] else None,
                      "n_candidates": len(cands), "signs_tested": len(A["signs"]),
                      **{f"n_{k}": v for k, v in sorted(classes.items())}}
    (out / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    lim = [r["amp_lim_median"] for r in rows if r["amp_lim_median"] is not None]
    plim = [r["p_lim_w"] for r in rows if r["p_lim_w"] is not None]
    report = {"shard": a.shard, "host": spec.get("known_system") or spec["gaia_candidate_id"],
              "spectra_used": len(usable), "rejected": {s["dp_id"]: s["reason"] for s in spectra if s["reason"]},
              "k_comp_kms": round(A["pred"]["k_comp_kms"], 3), "m2_mjup": round(A["pred"]["m2_msun"] * 1047.57, 3),
              "sigma_v_comp_median": round(float(np.median(A["pred"]["sigma_v_comp"])), 3),
              "sign_basis": A["sign_basis"], "reflex_slope_z": round(A["slope_z"], 2),
              "v_comp_rms_kms": round(float(np.std(A["pred"]["v_comp"])), 3), "self_injection": A["response"],
              "threshold_z": round(A["threshold"], 3), "ctrl_max_median": round(float(np.median(A["ctrl_max"])), 3),
              "ctrl_max_max": round(float(np.max(A["ctrl_max"])), 3),
              "amp_lim_median": float(np.median(lim)) if lim else None,
              "p_lim_w_median": float(np.median(plim)) if plim else None,
              "peaks": A["peaks"], "n_winsorised_px": A["P"]["n_winsor"],
              "downloaded_mb": round(info["downloaded_bytes"] / 1e6, 1), "load_s": round(t_load, 1),
              "wall_s": round(time.time() - t0, 1), "cpu_s": round(time.process_time() - c0, 1),
              "peak_rss_mb": peak_rss_mb()}
    (out / f"{a.shard}.report.json").write_text(json.dumps(report, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"{a.shard}: {len(usable)}/{len(spectra)} spectra, threshold z {A['threshold']:.2f}, "
          f"{len(A['peaks'])} peaks, {len(cands)} candidates, digest {ans['digest']}, "
          f"{time.time() - t0:.1f} s wall, {time.process_time() - c0:.1f} s CPU")
    return 0


if __name__ == "__main__":
    sys.exit(main())
