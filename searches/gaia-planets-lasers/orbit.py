"""Companion velocities from a Gaia DR4 astrometric orbit (nss_two_body_orbit), with Monte Carlo uncertainties.

Conventions (Gaia DR4 data model, nss_two_body_orbit, checked 2026-12-09):

* t_periastron is in days relative to gaia_source.ref_epoch, J2017.5 = JD 2457936.875 (TCB).
* semi_major_axis is the photocentre's angular semi-major axis (mas). For a dark companion the photocentre is the
  star, so a_star [au] = semi_major_axis / parallax.
* arg_periastron is the photocentre's argument of periastron. Without radial velocities "the zero point is the
  node whose position angle is between 0 and 180 degrees": an astrometric-only orbit fixes the star's radial
  velocity curve only up to its sign. The pipeline therefore tests both signs unless the solution includes radial
  velocities (AstroSpectroSB1) or the spectra themselves decide it (search.py, sign test).

Star:      v_star(t) = s * K_star * (cos(nu + omega) + e cos(omega)),  s = +1 or -1
Companion: v_comp(t) = -(M1 / M2) * v_star(t)
with K_star = 2 pi a_star sin(i) / (P sqrt(1 - e^2)) and M2 solved from a_star^3 = M2^3 P^2 / (M1 + M2)^2
(au, years, solar masses). The barycentric systemic velocity gamma is added by the caller.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

JD_REF = 2457936.875          # J2017.5, gaia_source.ref_epoch of DR4
AU_PER_YR_KMS = 4.740470463533348
N_MC = 1000                   # Monte Carlo draws of the orbit (pre-registered)

# Fitted parameters, in bit_index order, for the solution types whose correlation vector we decode. The vector is
# the upper triangle of the correlation matrix in column-major order (Gaia convention).
FITTED = {
    ("Orbital", 8191): ["ra", "dec", "parallax", "pmra", "pmdec", "semi_major_axis", "arg_periastron",
                        "pos_ascending_node", "inclination", "eccentricity", "period", "t_periastron"],
    ("OrbitalAlternative", 262143): ["ra", "dec", "parallax", "pmra", "pmdec", "a_thiele_innes", "b_thiele_innes",
                                     "f_thiele_innes", "g_thiele_innes", "eccentricity", "period", "t_periastron",
                                     "semi_major_axis", "arg_periastron", "pos_ascending_node", "inclination",
                                     "astrometric_jitter"],
}
MC_PARAMS = ["parallax", "semi_major_axis", "arg_periastron", "inclination", "eccentricity", "period", "t_periastron"]


def seed_of(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)


def kepler_E(M: np.ndarray, e: np.ndarray) -> np.ndarray:
    """Eccentric anomaly (Newton iterations, vectorised; e < 1)."""
    M = np.mod(M, 2 * np.pi)
    E = np.where(e > 0.8, np.pi * np.ones_like(M), M)
    for _ in range(60):
        f = E - e * np.sin(E) - M
        E = E - f / (1 - e * np.cos(E))
    return E


def true_anomaly(t_days, P, Tp, e):
    M = 2 * np.pi * (t_days - Tp) / P
    E = kepler_E(M, e)
    return 2 * np.arctan2(np.sqrt(1 + e) * np.sin(E / 2), np.sqrt(1 - e) * np.cos(E / 2))


def companion_mass(a_star_au, P_days, M1):
    """M2 (solar masses) from a_star^3 = M2^3 P^2/(M1+M2)^2 (bisection in log M2, vectorised)."""
    a3 = np.asarray(a_star_au, float) ** 3
    P2 = (np.asarray(P_days, float) / 365.25) ** 2
    M1 = np.asarray(M1, float)
    lo = np.full(np.broadcast(a3, P2, M1).shape, -7.0)
    hi = np.full_like(lo, 2.0)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        m2 = 10 ** mid
        f = m2 ** 3 * P2 / (M1 + m2) ** 2 - a3
        hi = np.where(f > 0, mid, hi)
        lo = np.where(f > 0, lo, mid)
    return 10 ** (0.5 * (lo + hi))


def velocities(t_days, p: dict) -> dict:
    """Nominal star and companion radial velocities (km/s, sign s = +1) at times t_days (days from J2017.5) for
    one orbit dict p (period, t_periastron, eccentricity, arg_periastron, inclination, semi_major_axis, parallax,
    m1). Works with numpy arrays in every parameter (Monte Carlo draws along axis 0)."""
    P, Tp, e = p["period"], p["t_periastron"], p["eccentricity"]
    w, inc = np.radians(p["arg_periastron"]), np.radians(p["inclination"])
    a_star = p["semi_major_axis"] / p["parallax"]
    nu = true_anomaly(t_days, P, Tp, e)
    K_star = 2 * np.pi * a_star * np.abs(np.sin(inc)) / ((P / 365.25) * np.sqrt(1 - e ** 2)) * AU_PER_YR_KMS
    if p.get("k_star") is not None:          # AstroSpectroSB1: the spectroscopic semi-amplitude is measured
        K_star = p["k_star"]
    v_star = K_star * (np.cos(nu + w) + e * np.cos(w))
    m2 = companion_mass(a_star, P, p["m1"])
    return {"v_star": v_star, "v_comp": -(p["m1"] / m2) * v_star, "k_star": K_star, "m2": m2,
            "k_comp": K_star * p["m1"] / m2}


def covariance(sol: dict) -> tuple[list[str], np.ndarray]:
    """Covariance of MC_PARAMS from the solution's errors and (when decodable) its correlation vector."""
    err = np.array([float(sol.get(k + "_error") or 0.0) for k in MC_PARAMS])
    C = np.diag(err ** 2)
    names = FITTED.get((sol.get("solution_type"), int(float(sol.get("bit_index") or 0))))
    corr = sol.get("correlations")
    if names and corr:
        vals = [float(x) for x in str(corr).strip("()[] ").split(",") if x.strip()]
        n = len(names)
        if len(vals) == n * (n - 1) // 2:
            R = np.eye(n)
            k = 0
            for j in range(1, n):            # column-major upper triangle
                for i in range(j):
                    R[i, j] = R[j, i] = vals[k]
                    k += 1
            idx = [names.index(x) if x in names else None for x in MC_PARAMS]
            for a, ia in enumerate(idx):
                for b, ib in enumerate(idx):
                    if a != b and ia is not None and ib is not None:
                        C[a, b] = R[ia, ib] * err[a] * err[b]
    return MC_PARAMS, C   # orbit_draws clips negative eigenvalues (rounded correlations can make C slightly indefinite)


def orbit_draws(sol: dict, n: int = N_MC, seed: int = 0) -> dict:
    """n Monte Carlo draws of the orbit (dict of arrays, shape (n, 1)), clipped to physical values. Row 0 is the
    nominal solution."""
    names, C = covariance(sol)
    mu = np.array([float(sol[k]) for k in names])
    rng = np.random.default_rng(seed)
    vals, vecs = np.linalg.eigh(0.5 * (C + C.T))
    L = vecs * np.sqrt(np.clip(vals, 0, None))
    X = mu + rng.standard_normal((n, len(mu))) @ L.T
    X[0] = mu
    d = {k: X[:, i:i + 1] for i, k in enumerate(names)}
    d["eccentricity"] = np.clip(d["eccentricity"], 0.0, 0.99)
    d["parallax"] = np.clip(d["parallax"], 1e-3, None)
    d["semi_major_axis"] = np.clip(d["semi_major_axis"], 1e-4, None)
    d["period"] = np.clip(d["period"], 0.1, None)
    m1, m1e = float(sol["m1"]), float(sol.get("m1_error") or 0.0)
    m1d = m1 + m1e * rng.standard_normal((n, 1))
    m1d[0] = m1
    d["m1"] = np.clip(m1d, 0.05, None)
    if sol.get("k_star") not in (None, ""):
        ks, kse = float(sol["k_star"]), float(sol.get("k_star_error") or 0.0)
        kd = ks + kse * rng.standard_normal((n, 1))
        kd[0] = ks
        d["k_star"] = np.clip(kd, 0.0, None)
    return d


def predict(sol: dict, t_days: np.ndarray, seed: int = 0) -> dict:
    """Nominal companion velocity (sign +1) at each time, its Monte Carlo standard deviation, and the nominal
    star velocity, companion mass and semi-amplitudes."""
    t = np.asarray(t_days, float)[None, :]
    d = orbit_draws(sol, seed=seed)
    v = velocities(t, d)
    vc = v["v_comp"]
    return {"v_comp": vc[0], "sigma_v_comp": vc[1:].std(axis=0), "v_star": v["v_star"][0],
            "m2_msun": float(v["m2"][0, 0]), "k_star_kms": float(np.ravel(v["k_star"])[0]),
            "k_comp_kms": float(np.ravel(v["k_comp"])[0])}


def bjd_to_tdays(bjd):
    return np.asarray(bjd, float) - JD_REF


__all__ = ["JD_REF", "N_MC", "predict", "velocities", "orbit_draws", "covariance", "companion_mass",
           "true_anomaly", "kepler_E", "seed_of", "bjd_to_tdays"]


if __name__ == "__main__":   # tiny self-check: a 1 M_J planet at 1 au around the Sun seen edge-on
    a_au = 9.546e-4 * 1.0 / (1 + 9.546e-4)
    p = {"period": 365.25 * math.sqrt(1 / (1 + 9.546e-4)), "t_periastron": 0.0, "eccentricity": 0.0,
         "arg_periastron": 0.0, "inclination": 90.0, "semi_major_axis": a_au * 100.0, "parallax": 100.0, "m1": 1.0}
    v = velocities(np.array([0.0]), p)
    print(f"K_star {v['k_star'] * 1000:.2f} m/s (expect ~28.4), M2 {v['m2'] / 9.546e-4:.3f} M_J, "
          f"K_comp {v['k_comp']:.2f} km/s (expect ~29.8)")
