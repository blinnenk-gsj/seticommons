"""Offline tests for the Gaia planet-candidate laser search. Run from the search folder:  python -m pytest tests -q

The fixture (tests/fixtures/) holds 16 real ESO HARPS 1-D spectra of GJ 876 (Gaia DR4 2603090003484152064, the
test shard h2603090003484152064-HARPS03-b1), cut to 5500-5550 A and written as small FITS files by
tests/make_fixture.py, and the test shard's spec with that band. ESO archive data, public.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import archives   # noqa: E402
import orbit   # noqa: E402
import search   # noqa: E402
import make_fixture   # noqa: E402
from opensetikit import canonical   # noqa: E402
from opensetikit.plan import check_shard, shard_spec   # noqa: E402

FIX = HERE / "fixtures"
KEY = "h2603090003484152064-HARPS03-b1"
FIXTURE_DIGEST = None   # filled in below from fixtures/expected.json (written when the fixture was made)


def _expected():
    p = FIX / "expected.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def test_orbit_jupiter_sun():
    q = 9.546e-4
    p = {"period": 365.25 / math.sqrt(1 + q), "t_periastron": 0.0, "eccentricity": 0.0, "arg_periastron": 0.0,
         "inclination": 90.0, "semi_major_axis": q / (1 + q) * 100.0, "parallax": 100.0, "m1": 1.0}
    v = orbit.velocities(np.array([0.0, 91.3]), p)
    assert abs(v["k_star"] * 1000 - 28.4) < 0.2            # m/s
    assert abs(v["m2"] / q - 1) < 1e-3
    assert np.allclose(v["v_comp"], -v["v_star"] / v["m2"] * 1.0)
    assert abs(v["v_star"][0] - v["k_star"]) < 1e-9       # omega = 0, at periastron = ascending node: v = +K


def test_companion_mass_inverts_kepler():
    for m1, m2, P in ((1.0, 0.002, 400.0), (0.35, 0.0021, 61.0), (1.2, 0.02, 2000.0)):
        a_rel = ((m1 + m2) * (P / 365.25) ** 2) ** (1 / 3)
        got = orbit.companion_mass(a_rel * m2 / (m1 + m2), P, m1)
        assert abs(got / m2 - 1) < 1e-6


def test_orbit_draws_are_deterministic_and_nominal_first():
    spec = shard_spec(KEY, FIX / "shards.json")
    a = orbit.orbit_draws(spec["orbit"], n=50, seed=1)
    b = orbit.orbit_draws(spec["orbit"], n=50, seed=1)
    assert all(np.array_equal(a[k], b[k]) for k in a)
    assert a["period"][0, 0] == spec["orbit"]["period"]


def test_fits_reader_roundtrip(tmp_path):
    wave = np.linspace(5000, 5010, 1001)
    flux = np.linspace(1, 2, 1001).astype(np.float32)
    h = {"OBJECT": "TEST", "SNR": 55.5, "SPECSYS": "BARYCENT", "ESO DRS BJD": 2455000.123456, "ESO DRS BERV": -12.5}
    make_fixture.write_fits(tmp_path / "x.fits", h, wave, flux)
    s = archives.read_adp((tmp_path / "x.fits").read_bytes())
    assert np.allclose(s["wave"], wave, rtol=1e-6) and np.allclose(s["flux"], flux)
    assert archives.header_bjd_berv(s["header"]) == (2455000.123456, -12.5)
    assert s["header"]["SNR"] == 55.5 and s["header"]["OBJECT"] == "TEST"
    with pytest.raises(ValueError):
        archives.eso_url("ADP.2014-09-29T13:27:18.277; rm -rf /")


def test_gumbel_threshold():
    rng = np.random.default_rng(0)
    m = rng.gumbel(5.0, 0.3, 200000)
    thr, mu, beta = search.gumbel_threshold(m, 1e-4)
    assert abs(mu - 5.0) < 0.01 and abs(beta - 0.3) < 0.01
    assert abs(thr - (5.0 - 0.3 * math.log(-math.log(1 - 1e-4)))) < 0.05


def test_fixture_digest_is_stable(tmp_path):
    for out in ("a", "b"):
        assert search.main(["--shard", KEY, "--input", str(FIX / "spectra"), "--out", str(tmp_path / out),
                            "--shards-file", str(FIX / "shards.json")]) == 0
    da = canonical.digest(tmp_path / "a" / f"{KEY}.csv")
    assert da == canonical.digest(tmp_path / "b" / f"{KEY}.csv")
    exp = _expected()
    if exp.get("digest"):
        assert da == exp["digest"]
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert check_shard(ans) == []
    assert ans["n_input_rows"] == 16
    rep = json.loads((tmp_path / "a" / f"{KEY}.report.json").read_text(encoding="utf-8"))
    assert rep["threshold_z"] > 0 and rep["self_injection"]["lines"] >= 3


def test_injected_line_is_recovered():
    spec = shard_spec(KEY, FIX / "shards.json")
    spectra, _ = search.load_spectra(spec, FIX / "spectra", None)
    usable = search.select_usable(spec, spectra)
    base = search.analyse(usable, spec, n_ctrl=200, seed=3)
    assert not [p for p in base["peaks"] if p["class"] == "candidate"]
    t = orbit.bjd_to_tdays([s["bjd"] for s in usable])
    pred = orbit.predict(spec["orbit"], t, seed=orbit.seed_of(spec["source_id"]))
    s = base["signs"][0]
    v = (spec.get("radial_velocity") or 0.0) + s * pred["v_comp"]
    lam0 = 5525.0
    A = search.analyse(usable, spec, inject={"lam": [lam0], "amp": [0.3], "v": v}, threshold=base["threshold"])
    hits = [p for p in A["peaks"] if p["sign"] == s and abs(p["lam_a"] - lam0) < 0.3]
    assert hits and max(hits, key=lambda p: p["z"])["class"] == "candidate"
    # a line fixed in the barycentric frame (not moving with the companion) is not a candidate there
    B = search.analyse(usable, spec, inject={"lam": [lam0], "amp": [0.3], "v": np.zeros(len(usable))},
                       threshold=base["threshold"])
    assert not [p for p in B["peaks"] if p["class"] == "candidate" and abs(p["lam_a"] - lam0) < 0.3]


def test_shard_keys_and_specs():
    table = json.loads((ROOT / "shards.json").read_text(encoding="utf-8"))
    assert len(table) >= 10
    for k, spec in table.items():
        assert k.startswith("h" + spec["source_id"] + "-") and len(k) <= 40
        assert 20 <= len(spec["spectra"]) <= 80
        assert all(archives.DP_ID.match(d) for d in spec["spectra"])
    assert KEY in table
