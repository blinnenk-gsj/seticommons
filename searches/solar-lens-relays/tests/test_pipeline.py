"""Offline tests: geometry, the linker on synthetic data, and the full pipeline on a small real-data fixture."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import archives   # noqa: E402
import relaytrack as rt   # noqa: E402
import search   # noqa: E402

FIX = HERE / "fixtures"


def sep_arcsec(ra1, dec1, ra2, dec2):
    v = rt.radec_to_vec(ra1, dec1) @ rt.radec_to_vec(ra2, dec2)
    return math.degrees(math.acos(min(1.0, float(v)))) * 3600


def hms(h, m, s):
    return 15 * (h + m / 60 + s / 3600)


def dms(d, m, s):
    return d + m / 60 + s / 3600


def test_sun_position_j2000():
    ra, dec = rt.vec_to_radec(rt.sun_geocentric(51544.5))
    # JPL Horizons geometric Sun at 2000-01-01 12:00 TT: RA 281.29, Dec -23.03 (to 0.01 deg)
    assert abs(float(ra) - 281.29) < 0.02 and abs(float(dec) + 23.03) < 0.02


def test_alpha_cen_antipode_matches_tusay2022():
    """Tusay et al. 2022 (arXiv:2206.14807) Fig. 3, alpha Cen A on UT 2021-11-06, read off the figure (about 10"):
    receiver 550 AU at 2h39m24.6s +60d54m11s, 1000 AU at +60d52m08s; transmitter 550 AU at 2h39m20.3s +60d54m11s.
    Their S-band beam FWHM is about 4 arcmin; we require agreement within 30 arcsec."""
    s = rt.Star(219.902058332, -60.833992688, 2000.0, 743.0, -3679.25, 473.67, -22.39)
    mjd = 59524.3
    for z, tau, ra, dec in ((550, -2 * 550 * rt.AU_LIGHT_YR, hms(2, 39, 24.6), dms(60, 54, 11)),
                            (1000, -2 * 1000 * rt.AU_LIGHT_YR, hms(2, 39, 24.8), dms(60, 52, 8)),
                            (550, 2 * s.dist_pc * rt.PC_LIGHT_YR, hms(2, 39, 20.3), dms(60, 54, 11))):
        r, d = rt.vec_to_radec(rt.relay_vec(s, mjd, 1 / z, tau))
        assert sep_arcsec(float(r), float(d), ra, dec) < 30.0


def test_parallax_loop_radius():
    s = rt.Star(269.448, 4.7437, 2017.5, 546.94, -801.66, 10364.29, -110.37)   # Barnard's star
    t = np.arange(60000, 60366, 2.0)
    tr = rt.Track(s)
    xy550 = tr.xy(t, 1 / 550, 0.0)
    xyinf = tr.xy(t, 1e-9, 0.0)
    r = np.hypot(*(xy550 - xyinf).T)
    assert 360 < r.max() < 380          # 1 AU / 550 AU = 375 arcsec (Earth-Sun distance varies by 1.7%)


def test_fit_recovers_box_point():
    s = rt.Star(269.448, 4.7437, 2017.5, 546.94, -801.66, 10364.29, -110.37)
    tr = rt.Track(s)
    rng = np.random.default_rng(1)
    f = rng.random((50, 2))
    t = 56000 + rng.random(50) * 3000
    xy = tr.xy_frac(t, f)
    fit, res = tr.fit(t, xy)
    assert np.all(res < 0.01)
    assert np.allclose(fit, f, atol=1e-3)
    # a point 5 arcsec outside the middle of the box's w = max edge (along the edge's normal) is 5 arcsec away
    t1 = t[:1]
    edge = tr.xy_frac(t1, np.array([[1.0, 0.5]]))[0]
    e = tr.xy_frac(t1, np.array([[1.0, 1.0]]))[0] - tr.xy_frac(t1, np.array([[1.0, 0.0]]))[0]
    nrm = np.array([-e[1], e[0]]) / np.hypot(*e)
    centre = tr.xy_frac(t1, np.array([[0.5, 0.5]]))[0]
    if nrm @ (edge - centre) < 0:
        nrm = -nrm
    _, r2 = tr.fit(t1, (edge + 5.0 * nrm)[None])
    assert abs(float(r2[0]) - 5.0) < 0.1


def test_linker_finds_relay_and_rejects_stars_and_wrong_parallax():
    s = rt.Star(269.448, 4.7437, 2017.5, 546.94, -801.66, 10364.29, -110.37)
    tr = rt.Track(s)
    rng = np.random.default_rng(2)
    nights = np.array([55100, 55160, 55400, 55500, 55800, 56100, 56300])
    mjd = nights + 0.4
    f = np.array([0.3, 0.6])
    relay = tr.xy_frac(mjd, np.broadcast_to(f, (len(mjd), 2))) + rng.normal(0, 0.1, (len(mjd), 2))
    # 300 stars spread over the region, seen every night
    stars = rng.uniform(-500, 500, (300, 2))
    xy = np.vstack([relay] + [stars] * len(nights))
    t = np.concatenate([mjd] + [np.full(300, m) for m in mjd])
    nt = np.floor(t).astype(np.int64)
    det = {"mjd": t, "ra": np.zeros(len(t)), "dec": np.zeros(len(t))}
    cor = tr.corners(t)
    mid = cor.mean(1)
    rad = np.max(np.hypot(cor[..., 0] - mid[:, None, 0], cor[..., 1] - mid[:, None, 1]), axis=1)
    dist = np.hypot(*(xy - mid).T)
    near = np.nonzero(dist <= rad + 2)[0]
    fit, res = tr.fit(t[near], xy[near])
    on = near[res <= search.TOL_OPT]
    nst = search.static_counts(xy, t, nt, on, fit[res <= search.TOL_OPT], tr, search.TOL_OPT)
    moving = on[nst < search.STATIC_N]
    assert set(range(len(mjd))) <= set(moving.tolist())          # the relay's detections are not stationary
    assert all(i < len(mjd) for i in moving)                       # every star on the track is stationary
    links = search.link(tr, t[moving], xy[moving], nt[moving], search.TOL_OPT, search.N_NIGHTS_OPT)
    assert len(links) == 1 and len(links[0][0]) == len(mjd)
    z, tau = tr.params(links[0][1])
    assert abs(1 / z - (tr.lo[0] + 0.3 * tr.scale[0])) < 0.02 * tr.scale[0]
    # the same detections under a time-shifted parallax do not link
    bad = rt.Track(s, sun_shift_days=120)
    fb, rb = bad.fit(mjd, relay)
    keep = rb <= search.TOL_OPT
    assert len(search.link(bad, mjd[keep], relay[keep], np.floor(mjd[keep]).astype(np.int64), search.TOL_OPT, 2)) == 0


def test_sin_wcs_roundtrip():
    h = {"CRPIX1": 100.0, "CRPIX2": 120.0, "CRVAL1": 89.4, "CRVAL2": -4.7, "CDELT1": -1 / 3600, "CDELT2": 1 / 3600,
         "CTYPE1": "RA---SIN"}
    w = archives.SinWCS(h)
    x, y = w.world_to_pix(89.41, -4.69)
    ra, dec = w.pix_to_world(x, y)
    assert sep_arcsec(float(ra), float(dec), 89.41, -4.69) < 1e-3
    assert x < 99   # east (larger RA) is to the left
    assert abs(w.pixscale_arcsec - 1.0) < 1e-9


def test_eirp_units():
    # 1 mJy over 2 GHz at 550 AU
    p = search.eirp(1e-29 * 2e9, 550.0)
    assert 1.6e9 < p < 1.8e9     # 4 pi (550 AU)^2 x 2e-20 W m^-2


@pytest.mark.skipif(not (FIX / "fixture.json").exists(), reason="fixture not built")
def test_offline_fixture_digest(tmp_path):
    meta = json.loads((FIX / "fixture.json").read_text(encoding="utf-8"))
    rc = search.main(["--shard", meta["shard"], "--input", str(FIX), "--out", str(tmp_path)])
    assert rc == 0
    ans = json.loads((tmp_path / f"{meta['shard']}.answer.json").read_text(encoding="utf-8"))
    assert ans["digest"] == meta["digest"]
    assert ans["n_candidates"] == meta["n_candidates"]
