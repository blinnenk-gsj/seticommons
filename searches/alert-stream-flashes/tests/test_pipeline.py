"""Offline tests: synthetic checks of each rule, and a real-data fixture (a subset of the test night's alerts)."""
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
import alertdata   # noqa: E402
import ellipsoid   # noqa: E402
import search   # noqa: E402
from opensetikit import canonical, plan   # noqa: E402

FIX = HERE / "fixtures"
FIX_KEY = "ztfa-20260827"


# ------------------------------------------------------------------ ellipsoid geometry

def test_extragalactic_crossing_formula():
    a = {"name": "X", "ra": 0.0, "dec": 0.0, "t_jd": 2460000.0, "dist_kpc": None}
    # star at 100 pc, 90 deg from the anchor: delay = d (1 - cos 90) = 326.16 yr
    th, t, sig = ellipsoid.crossing(a, np.array([90.0]), np.array([0.0]), np.array([10.0]), np.array([0.1]))
    assert th[0] == pytest.approx(90.0)
    assert (t[0] - a["t_jd"]) / 365.25 == pytest.approx(326.1563777, rel=1e-9)
    assert sig[0] == pytest.approx((t[0] - a["t_jd"]) * 0.01)


def test_galactic_formula_tends_to_extragalactic():
    near = {"name": "G", "ra": 10.0, "dec": 20.0, "t_jd": 2450000.0, "dist_kpc": 1e6}
    far = dict(near, dist_kpc=None)
    args = (np.array([40.0]), np.array([-5.0]), np.array([20.0]), np.array([0.2]))
    assert ellipsoid.crossing(near, *args)[1][0] == pytest.approx(ellipsoid.crossing(far, *args)[1][0], abs=0.05)


def test_star_behind_observer_from_anchor_crosses_first():
    a = {"name": "X", "ra": 0.0, "dec": 0.0, "t_jd": 0.0, "dist_kpc": None}
    _, t, _ = ellipsoid.crossing(a, np.array([0.5, 180.0]), np.array([0.0, 0.0]), np.array([10.0, 10.0]),
                                 np.array([0.1, 0.1]))
    assert t[0] < t[1]


# ------------------------------------------------------------------ synthetic alerts

def _alert(oid="ZTF00test", det=(), fp=(), field=500, rcid=10, ssd=-999.0):
    c = {"candid": 1, "jd": max([d[0] for d in det] or [2460000.9]), "fid": 2, "field": field, "rcid": rcid,
         "ra": 10.0, "dec": 20.0, "magpsf": 19.0, "sigmapsf": 0.1, "isdiffpos": "t", "drb": 0.99, "nbad": 0,
         "ssdistnr": ssd, "xpos": 100.0, "ypos": 100.0}
    prv = [{"candid": 100 + i, "jd": t, "fid": b, "magpsf": m, "sigmapsf": 0.1, "isdiffpos": "t", "drb": 0.99,
            "nbad": 0, "ssdistnr": -999.0} for i, (t, b, m) in enumerate(det)]
    fps = [{"jd": t, "fid": b, "field": field, "rcid": rcid, "forcediffimflux": f, "forcediffimfluxunc": s,
            "magzpsci": 23.9, "procstatus": "0"} for t, b, f, s in fp]
    c["candid"] = 99
    return {"objectId": oid, "schemavsn": "4.02", "c": c, "prv": prv, "fp": fps}


def test_rule_c_single_band_flash():
    det = [(2460000.80, 2, 18.0), (2460001.80, 2, 18.0), (2460002.80, 2, 18.0)]
    fp = [(2460000.70 + i, 1, 0.5, 3.0) for i in range(3)] + [(2460000.80 + i, 2, 60.0, 3.0) for i in range(3)]
    a = _alert(det=det, fp=fp)
    det_t, fp_t = search.light_curves(a)
    rows = search.rule_c(a, det_t, fp_t)
    r = [x for x in rows if x["band"] == "r"][0]
    assert r["class"] == "single_band" and r["stat"] > 10


def test_rule_c_two_band_source_is_not_flagged():
    det = [(2460000.80, 2, 18.0), (2460001.80, 2, 18.0), (2460002.80, 2, 18.0)]
    fp = [(2460000.70 + i, 1, 40.0, 3.0) for i in range(3)]
    a = _alert(det=det, fp=fp)
    rows = search.rule_c(a, *search.light_curves(a))
    assert rows and all(r["class"] == "multi_band" for r in rows)


def test_rule_c_needs_two_nights():
    det = [(2460000.80, 2, 18.0), (2460000.82, 2, 18.0), (2460000.84, 2, 18.0)]
    fp = [(2460000.70 + i * 0.05, 1, 0.5, 3.0) for i in range(4)]
    a = _alert(det=det, fp=fp)
    assert search.rule_c(a, *search.light_curves(a)) == []


def test_known_sso_detection_is_not_good():
    assert not search.good_detection({"isdiffpos": "t", "magpsf": 18, "drb": 0.9, "nbad": 0, "ssdistnr": 2.0})
    assert search.good_detection({"isdiffpos": "t", "magpsf": 18, "drb": 0.9, "nbad": 0, "ssdistnr": -999.0})


def _sampling(rng, n_nights=30, per_night=2):
    t = []
    for k in range(n_nights):
        base = 2460000.70 + k + rng.uniform(0, 0.05)
        t += [base + 0.04 * j for j in range(per_night)]
    return np.array(t)


def test_rule_b_recovers_strong_tophat():
    rng = np.random.default_rng(1)
    t = _sampling(rng)
    s = np.full(len(t), 5.0)
    p, q = 1.7317, 0.15
    f = rng.normal(0, 5.0, len(t)) + 200.0 * (((t / p) + 0.3) % 1.0 < q)
    r = search.b_test(t, f, s)
    assert r is not None and r["class"] == "periodic_tophat"
    assert abs(r["period"] / p - 1) < 0.02


def test_rule_b_prefers_sinusoid_for_sinusoid():
    rng = np.random.default_rng(2)
    t = _sampling(rng)
    s = np.full(len(t), 5.0)
    f = rng.normal(0, 5.0, len(t)) + 100.0 * (1 + np.sin(2 * np.pi * t / 2.3))
    r = search.b_test(t, f, s)
    assert r is None or r["class"] != "periodic_tophat"


def test_rule_b_noise_only_not_eligible():
    rng = np.random.default_rng(3)
    t = _sampling(rng)
    assert search.b_test(t, rng.normal(0, 5.0, len(t)), np.full(len(t), 5.0)) is None


def test_quadrant_map_and_membership():
    rng = np.random.default_rng(4)
    alerts = []
    for i in range(30):
        x, y = rng.uniform(0, 3072), rng.uniform(0, 3080)
        alerts.append({"objectId": f"o{i}", "c": {"field": 1, "rcid": 0, "xpos": x, "ypos": y, "jd": 2460000.8,
                                                   "ra": 150.0 + (x - 1536) * 1.012 / 3600 / math.cos(math.radians(30)),
                                                   "dec": 30.0 + (y - 1540) * 1.012 / 3600, "diffmaglim": 20.5}})
    maps = search.quadrant_maps([search.slim(a) for a in alerts])
    assert (1, 0) in maps
    assert search.on_quadrant(maps[(1, 0)], 150.0, 30.0)
    assert not search.on_quadrant(maps[(1, 0)], 151.0, 30.0)


# ------------------------------------------------------------------ real-data fixture

def _fixture_alerts():
    return alertdata.load_compact(FIX / f"{FIX_KEY}.jsonl.gz")


def test_fixture_is_small():
    assert (FIX / f"{FIX_KEY}.jsonl.gz").stat().st_size <= 1_000_000


def test_run_shard_ignores_repeated_alerts():
    alerts = _fixture_alerts()
    once = search.run_shard(alerts, [])
    twice = search.run_shard(alerts + alerts[:100], [])
    assert once == twice


def test_compact_roundtrip(tmp_path):
    alerts = _fixture_alerts()[:50]
    alertdata.save_compact(tmp_path / "x.jsonl.gz", alerts)
    assert alertdata.load_compact(tmp_path / "x.jsonl.gz") == alerts


def test_fixture_shard_digest_and_answer(tmp_path):
    exp = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
    rc = search.main(["--shard", FIX_KEY, "--input", str(FIX), "--out", str(tmp_path)])
    assert rc == 0
    d = canonical.digest(tmp_path / f"{FIX_KEY}.csv")
    ans = json.loads((tmp_path / f"{FIX_KEY}.answer.json").read_text(encoding="utf-8"))
    assert plan.check_shard(ans) == []
    assert ans["digest"] == d
    assert d == exp["digest"]
    assert ans["n_candidates"] == exp["n_candidates"]
    # second run, same bytes
    search.main(["--shard", FIX_KEY, "--input", str(FIX), "--out", str(tmp_path / "again")])
    assert canonical.digest(tmp_path / "again" / f"{FIX_KEY}.csv") == d
