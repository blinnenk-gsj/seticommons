"""Where a solar-gravitational-lens relay for a nearby star would appear on our sky (numpy only).

A relay that uses the Sun as a lens toward a star sits on the line from that star through the Sun, beyond the
lens's first focus (about 550 AU), on the far side of the Sun from the star: near the star's antipode. Seen from
Earth it shows an annual parallax loop of radius 1 AU / z (6.3 arcmin at 550 AU, 3.4 arcmin at 1,000 AU).

Model (Tusay et al. 2022, arXiv:2206.14807, eqs. 5-7). With S(t) and E(t) the Sun and Earth, x(t) the apparent
(catalogue, astrometric) direction of the star from the Sun at time t, and z the Sun-relay distance:

    P(z, tau) = S(t) - z * x(t + tau),   seen from Earth along  P - E = (S - E) - z * x(t + tau)

tau = 0 is a relay aimed at where we see the star now; tau = +2 d/c a transmitter aimed at where the star will be
when its signal arrives (Tusay eq. 6); tau = -2 z/c a receiver (eq. 7). The search covers the whole box
z in [Z_MIN_AU, Z_MAX_AU] and tau in [-2 Z_MAX_AU / c, +2 d / c]; on the sky this box is a small parallelogram
that moves around the antipode during the year. Parameters are w = 1/z (1/AU) and tau (years).

The geocentric Sun vector uses the Astronomical Almanac low-precision formulae (0.01 deg), rotated to the J2000
ecliptic and equator. Its error moves the predicted relay position by < 0.1 arcsec at 550 AU. Light time across
the relay distance, the observer's position on Earth (< 0.02 arcsec) and the Sun's 1 R_sun wobble about the
line (the relay follows the Sun) are neglected. Times are MJD (UTC is used as TT; 69 s do not matter here).
"""
from __future__ import annotations

import math

import numpy as np

Z_MIN_AU = 550.0
Z_MAX_AU = 1000.0
AU_LIGHT_YR = 499.004784 / (365.25 * 86400.0)   # light time across 1 AU, in Julian years
PC_LIGHT_YR = 3.261563777                        # light time across 1 pc, in Julian years
MAS = math.pi / (180.0 * 3600.0 * 1000.0)
ARCSEC = 1000.0 * MAS
KMS_TO_PC_YR = 1.0227121650537077e-06            # 1 km/s in pc per Julian year
EPS_J2000 = math.radians(23.4392911)
PREC_DEG_PER_CY = 1.396971                       # general precession in longitude (deg per Julian century)


def mjd_to_jyear(mjd):
    return 2000.0 + (np.asarray(mjd, dtype=float) - 51544.5) / 365.25


def jyear_to_mjd(y):
    return 51544.5 + (np.asarray(y, dtype=float) - 2000.0) * 365.25


def sun_geocentric(mjd) -> np.ndarray:
    """Geocentric position of the Sun (AU), ICRS/J2000 equatorial axes; shape (..., 3)."""
    n = np.asarray(mjd, dtype=float) - 51544.5
    L = np.radians(280.460 + 0.9856474 * n)
    g = np.radians(357.528 + 0.9856003 * n)
    lam = L + np.radians(1.915) * np.sin(g) + np.radians(0.020) * np.sin(2 * g)
    lam = lam + np.radians(20.496 / 3600.0)                       # remove annual aberration (geometric position)
    lam = lam - np.radians(PREC_DEG_PER_CY) * n / 36525.0          # equinox of date -> J2000
    R = 1.00014 - 0.01671 * np.cos(g) - 0.00014 * np.cos(2 * g)
    x = R * np.cos(lam)
    y = R * np.sin(lam) * math.cos(EPS_J2000)
    z = R * np.sin(lam) * math.sin(EPS_J2000)
    return np.stack([x, y, z], axis=-1)


def radec_to_vec(ra_deg, dec_deg) -> np.ndarray:
    ra, dec = np.radians(np.asarray(ra_deg, float)), np.radians(np.asarray(dec_deg, float))
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], axis=-1)


def vec_to_radec(v):
    v = np.asarray(v, float)
    v = v / np.linalg.norm(v, axis=-1, keepdims=True)
    ra = np.degrees(np.arctan2(v[..., 1], v[..., 0])) % 360.0
    dec = np.degrees(np.arcsin(np.clip(v[..., 2], -1, 1)))
    return ra, dec


class Star:
    """Linear space motion from catalogue astrometry (ICRS position at `epoch`, parallax mas, proper motions
    mas/yr with pmra = mu_alpha* cos(dec), radial velocity km/s or 0)."""

    def __init__(self, ra, dec, epoch, plx, pmra, pmdec, rv=0.0, name=""):
        self.name = name
        self.ra, self.dec, self.epoch = float(ra), float(dec), float(epoch)
        self.plx, self.pmra, self.pmdec, self.rv = float(plx), float(pmra), float(pmdec), float(rv or 0.0)
        d = 1000.0 / self.plx
        u = radec_to_vec(self.ra, self.dec)
        a, b = math.radians(self.ra), math.radians(self.dec)
        e_ra = np.array([-math.sin(a), math.cos(a), 0.0])
        e_de = np.array([-math.sin(b) * math.cos(a), -math.sin(b) * math.sin(a), math.cos(b)])
        self.p0 = d * u
        self.v = d * (self.pmra * MAS * e_ra + self.pmdec * MAS * e_de) + self.rv * KMS_TO_PC_YR * u
        self.dist_pc = d

    @classmethod
    def from_dict(cls, s: dict) -> "Star":
        return cls(s["ra"], s["dec"], s["epoch"], s["plx"], s["pmra"], s["pmdec"], s.get("rv") or 0.0,
                   s.get("name", ""))

    def direction(self, year) -> np.ndarray:
        """Unit vector from the Sun to the star at Julian year(s) `year` (apparent, i.e. catalogue, direction)."""
        y = np.asarray(year, float)[..., None]
        p = self.p0 + self.v * (y - self.epoch)
        return p / np.linalg.norm(p, axis=-1, keepdims=True)

    def tau_range(self) -> tuple[float, float]:
        """(tau_min, tau_max) in years: receiver at -2 Z_MAX/c, transmitter at +2 d/c."""
        return -2.0 * Z_MAX_AU * AU_LIGHT_YR, 2.0 * self.dist_pc * PC_LIGHT_YR


def relay_vec(star: Star, mjd, w, tau, sun_shift_days: float = 0.0) -> np.ndarray:
    """Geocentric unit vector toward the relay at time mjd, for w = 1/z (1/AU) and tau (yr). Broadcasts.
    sun_shift_days != 0 gives a deliberately wrong (time-shifted) parallax: the null model of calibrate.py."""
    mjd, w, tau = np.broadcast_arrays(np.asarray(mjd, float), np.asarray(w, float), np.asarray(tau, float))
    g = sun_geocentric(mjd + sun_shift_days)
    x = star.direction(mjd_to_jyear(mjd) + tau)
    v = g * w[..., None] - x                       # (S - E - z x) / z
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


class Plane:
    """Gnomonic tangent plane (arcsec) about a reference direction."""

    def __init__(self, ra0, dec0):
        self.ra0, self.dec0 = float(ra0), float(dec0)
        self.u0 = radec_to_vec(ra0, dec0)
        a, b = math.radians(ra0), math.radians(dec0)
        self.e1 = np.array([-math.sin(a), math.cos(a), 0.0])
        self.e2 = np.array([-math.sin(b) * math.cos(a), -math.sin(b) * math.sin(a), math.cos(b)])

    def project_vec(self, v) -> np.ndarray:
        v = np.asarray(v, float)
        c = v @ self.u0
        return np.stack([(v @ self.e1) / c, (v @ self.e2) / c], axis=-1) / ARCSEC

    def project(self, ra, dec) -> np.ndarray:
        return self.project_vec(radec_to_vec(ra, dec))

    def deproject(self, xy):
        xy = np.asarray(xy, float) * ARCSEC
        v = self.u0 + xy[..., 0:1] * self.e1 + xy[..., 1:2] * self.e2
        return vec_to_radec(v)


class Track:
    """The relay box of one star on a tangent plane centred on the star's antipode at `ref_year`."""

    def __init__(self, star: Star, ref_year: float = 2016.0, tau_max_override: float | None = None,
                 sun_shift_days: float = 0.0):
        self.star = star
        self.sun_shift_days = float(sun_shift_days)
        anti = -star.direction(ref_year)
        self.plane = Plane(*vec_to_radec(anti))
        tmin, tmax = star.tau_range()
        if tau_max_override is not None:
            tmax = tau_max_override
        self.lo = np.array([1.0 / Z_MAX_AU, tmin])
        self.hi = np.array([1.0 / Z_MIN_AU, tmax])
        self.scale = self.hi - self.lo                  # parameters are fitted as fractions of the box

    def xy(self, mjd, w, tau) -> np.ndarray:
        """Predicted tangent-plane position (arcsec) of the relay."""
        return self.plane.project_vec(relay_vec(self.star, mjd, w, tau, self.sun_shift_days))

    def xy_frac(self, mjd, f) -> np.ndarray:
        """Same, with box fractions f = (fw, ftau) in [0, 1] (last axis)."""
        f = np.asarray(f, float)
        p = self.lo + f * self.scale
        return self.xy(mjd, p[..., 0], p[..., 1])

    def corners(self, mjd) -> np.ndarray:
        """(..., 4, 2): the box corners on the sky at each mjd, in order (0,0), (1,0), (1,1), (0,1)."""
        m = np.asarray(mjd, float)[..., None]
        fc = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
        return self.xy_frac(m, np.broadcast_to(fc, m.shape[:-1] + (4, 2)))

    def outline_radius(self, mjd_lo: float, mjd_hi: float, step_days: float = 5.0) -> tuple[np.ndarray, float]:
        """Centre (arcsec, tangent plane) and radius (arcsec) of a circle holding the box over an MJD window."""
        t = np.arange(mjd_lo, mjd_hi + step_days, step_days)
        c = self.corners(t).reshape(-1, 2)
        mid = 0.5 * (c.min(0) + c.max(0))
        return mid, float(np.max(np.hypot(*(c - mid).T)))

    def _jac(self, mjd, f, h=1e-4):
        p0 = self.xy_frac(mjd, f)
        dw = (self.xy_frac(mjd, f + np.array([h, 0.0])) - p0) / h
        dt = (self.xy_frac(mjd, f + np.array([0.0, h])) - p0) / h
        return p0, np.stack([dw, dt], axis=-1)       # (..., 2), (..., 2, 2)

    def fit(self, mjd, xy, iters: int = 4):
        """Best box fractions for single detections (vectorised). Returns (f (...,2), residual arcsec (...))."""
        mjd = np.asarray(mjd, float)
        xy = np.asarray(xy, float)
        f = np.full(mjd.shape + (2,), 0.5)
        for _ in range(iters):
            p0, J = self._jac(mjd, f)
            f = box_ls(J[..., None, :, :], (xy - p0)[..., None, :], f)
        res = np.hypot(*(self.xy_frac(mjd, f) - xy).T) if xy.ndim == 2 else float(np.hypot(*(self.xy_frac(mjd, f) - xy)))
        return f, res

    def fit_joint(self, mjds, xys, iters: int = 5):
        """One box point for several detections. Returns (f (2,), per-detection residuals arcsec (m,))."""
        mjds = np.asarray(mjds, float)
        xys = np.asarray(xys, float)
        f = np.full(2, 0.5)
        for _ in range(iters):
            p0, J = self._jac(mjds, np.broadcast_to(f, mjds.shape + (2,)))
            f = box_ls(J[None], (xys - p0)[None], f[None])[0]
        res = np.hypot(*(self.xy_frac(mjds, np.broadcast_to(f, mjds.shape + (2,))) - xys).T)
        return f, res

    def params(self, f):
        p = self.lo + np.asarray(f, float) * self.scale
        return 1.0 / p[..., 0], p[..., 1]            # z (AU), tau (yr)


def box_ls(J, r, f0):
    """Minimise |sum_k J_k (f - f0) - r_k|^2 over f in [0, 1]^2, vectorised over leading axes.
    J: (..., m, 2, 2) Jacobians (position per unit f), r: (..., m, 2) residual vectors, f0: (..., 2)."""
    A = J.reshape(J.shape[:-3] + (-1, 2))                      # stack the m 2-vectors: (..., 2m, 2)
    b = r.reshape(r.shape[:-2] + (-1,))
    AtA = np.einsum("...ki,...kj->...ij", A, A)
    Atb = np.einsum("...ki,...k->...i", A, b)
    best = None
    cands = []
    det = AtA[..., 0, 0] * AtA[..., 1, 1] - AtA[..., 0, 1] * AtA[..., 1, 0]
    safe = np.where(np.abs(det) > 1e-30, det, 1.0)
    d0 = (AtA[..., 1, 1] * Atb[..., 0] - AtA[..., 0, 1] * Atb[..., 1]) / safe
    d1 = (AtA[..., 0, 0] * Atb[..., 1] - AtA[..., 1, 0] * Atb[..., 0]) / safe
    free = f0 + np.stack([d0, d1], axis=-1)
    inside = (np.abs(det) > 1e-30) & np.all((free >= 0) & (free <= 1), axis=-1)
    cands.append(np.where(inside[..., None], free, np.nan))
    for k in (0, 1):                     # parameter k fixed at an edge, the other free (then clamped)
        o = 1 - k
        for edge in (0.0, 1.0):
            dk = edge - f0[..., k]
            num = Atb[..., o] - AtA[..., o, k] * dk
            den = np.where(AtA[..., o, o] > 1e-30, AtA[..., o, o], 1.0)
            fo = np.clip(f0[..., o] + num / den, 0.0, 1.0)
            c = np.empty(f0.shape)
            c[..., k] = edge
            c[..., o] = fo
            cands.append(c)
    for c in cands:
        d = np.nan_to_num(c - f0, nan=0.0)
        resid = np.einsum("...ki,...i->...k", A, d) - b
        cost = np.where(np.isnan(c[..., 0]), np.inf, np.einsum("...k,...k->...", resid, resid))
        if best is None:
            best, bcost = np.nan_to_num(c, nan=0.5), cost
        else:
            better = cost < bcost
            best = np.where(better[..., None], np.nan_to_num(c, nan=0.5), best)
            bcost = np.where(better, cost, bcost)
    return best
