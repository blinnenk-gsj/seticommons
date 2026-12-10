"""Derive the WISE band constants used in search.py (BAND_K) from the published relative spectral responses.

A swarm that intercepts a fraction gamma of its star's light and re-radiates it as a blackbody at temperature T
adds, at frequency nu, the flux density  gamma * F_bol * pi B_nu(T) / (sigma T^4),  where F_bol is the star's
bolometric flux at Earth. AllWISE magnitudes convert to flux density with the zero points for a constant-F_nu
spectrum (Explanatory Supplement IV.4.h, Table 1 column 2: 309.540, 171.787, 31.674, 8.363 Jy). With the
per-photon response R(lambda) (Wright et al. 2010), any spectrum S is reported as the "flat-spectrum
equivalent"  F_flat(S) = integral(S R dlambda/lambda) / integral(R dlambda/lambda),  because a source with
constant F_nu = F0 gives magnitude 0. So the excess a swarm adds to the catalogue flux of band b is

    gamma * F_bol * K_b(T),    K_b(T) = F_flat(pi B_nu(T) / (sigma T^4))   [Jy per W m^-2]

This script downloads the four response curves from IRSA (WISE All-Sky Explanatory Supplement, section IV.4.h),
checks them against the published colour corrections (Wright et al. 2010 Table; e.g. 0.992, 0.994, 0.937, 0.993
for F_nu ~ nu^-1), and prints K_b(T). Run once; the numbers are frozen in search.py.

    python bandfactors.py            # needs network (about 0.3 MB)
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import USER_AGENT   # noqa: E402

URL = "https://irsa.ipac.caltech.edu/data/WISE/docs/release/All-Sky/expsup/figures/RSR-W{b}.txt"
LAM_ISO = {1: 3.3526, 2: 4.6028, 3: 11.5608, 4: 22.0883}    # micron, Wright et al. 2010
C, H, KB, SIGMA = 2.99792458e8, 6.62607015e-34, 1.380649e-23, 5.670374419e-8
TEMPS = (150.0, 300.0, 600.0)


def rsr(b: int, cache=HERE / "cache" / "rsr"):
    cache.mkdir(parents=True, exist_ok=True)
    p = cache / f"RSR-W{b}.txt"
    if not p.exists():
        req = urllib.request.Request(URL.format(b=b), headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as r:
            p.write_bytes(r.read())
    a = np.loadtxt(p, comments="#")
    return a[:, 0], a[:, 1]


def bnu(lam_um, T):
    nu = C / (np.asarray(lam_um) * 1e-6)
    return 2 * H * nu ** 3 / C ** 2 / np.expm1(H * nu / (KB * T))


def flat(lam, R, S):
    w = R / lam
    return float(np.trapezoid(S * w, lam) / np.trapezoid(w, lam))


def main() -> int:
    print("colour corrections f_c for F_nu ~ nu^-1 (published 0.992, 0.994, 0.937, 0.993):")
    ks = {}
    for b in (1, 2, 3, 4):
        lam, R = rsr(b)
        nu, nui = C / (lam * 1e-6), C / (LAM_ISO[b] * 1e-6)
        fc = flat(lam, R, nui / nu) / flat(lam, R, (nui / nu) ** 2)
        print(f"  W{b}: {fc:.4f}")
        ks[b] = [flat(lam, R, np.pi * bnu(lam, T) / (SIGMA * T ** 4)) * 1e26 for T in TEMPS]
    print("\nBAND_K = {   # Jy per (W m^-2) of bolometric flux, at T =", TEMPS)
    for b in (1, 2, 3, 4):
        print(f'    "w{b}": ({", ".join(f"{k:.6e}" for k in ks[b])}),')
    print("}")
    # check against the hunt's rule of thumb: Sun-like star, W3 and W4 absolute magnitudes about 3.3
    fbol = 3.828e26 / (4 * np.pi * (10 * 3.0857e16) ** 2)
    for b, f0 in ((3, 31.674), (4, 8.363)):
        phot = f0 * 10 ** (-0.4 * 3.3)
        print(f"Sun-like star, W{b}: excess at 300 K = {fbol * ks[b][1] / phot:.0f} gamma x photosphere")
    return 0


if __name__ == "__main__":
    sys.exit(main())
