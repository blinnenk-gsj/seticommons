"""Offline tests: frozen reference, hashing, the screening cascade, classes, shard packing and a full run on the real
fixture (rows of the test shard vu-000-0110: every outlier and control plus 3000 hash-chosen rows)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import build_reference   # noqa: E402
import search   # noqa: E402
import vudata   # noqa: E402
from opensetikit import canonical, plan   # noqa: E402

FIX = HERE / "fixtures"
EXPECTED = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def refs():
    return search.load_references()


@pytest.fixture(scope="module")
def rows():
    return search.load_rows(FIX, "fixture")


def test_reference_loads_and_matches_sha(refs):
    for m in search.MODELS:
        meta = refs[m].meta
        assert meta["n"] == len(refs[m].levels[-1][1])
        assert meta["modulus"] == build_reference.MODULUS[m]
        assert np.all(refs[m].levels[-1][1] % meta["modulus"] == 0)   # every reference id obeys the rule
        assert np.all(np.diff(refs[m].levels[-1][1]) > 0)
    assert refs["VADE_FAINT"].meta["n"] > 150_000 and refs["VADE_BRIGHT"].meta["n"] > 80_000


def test_hash_streams_are_fixed():
    sid = np.array([4295806720, 10140418622208, 4662914464195138176], dtype=np.int64)
    u = search.uniform01(sid, 7)
    assert np.all((u > 0) & (u < 1))
    assert search.uniform01(sid, 7).tolist() == u.tolist()          # deterministic
    assert not np.allclose(u, search.uniform01(sid, 8))              # streams differ
    z = search.normals(np.arange(1, 20001, dtype=np.int64), 0)
    assert abs(z.mean()) < 0.01 and abs(z.std() - 1) < 0.01
    assert EXPECTED["uniform01_stream7"] == [round(x, 12) for x in u.tolist()]


def test_cascade_is_exact(refs, rows):
    """Screening never drops a source whose exact score reaches the floor."""
    sid, model, lat, err = rows
    for code, m in enumerate(search.MODELS):
        r = np.nonzero(model == code)[0][:1500]
        x, e = lat[r].astype(float), err[r].astype(float)
        w = refs[m].weights(e)
        exact, _ = refs[m].exact(x, w, sid[r])
        floor = float(np.quantile(exact, 0.9))
        s, _ = refs[m].screened(x, w, sid[r], floor)
        keep = ~np.isnan(s)
        assert np.all(keep[exact >= floor])
        assert np.allclose(s[keep], exact[keep])


def test_self_is_excluded(refs):
    ref = refs["VADE_BRIGHT"]
    _c, rsid, y, _y2 = ref.levels[-1]
    x = y[:5].copy()
    w = np.ones_like(x)
    k, nn1 = ref.exact(x, w, rsid[:5])
    assert np.all(nn1 > 0)                         # the point itself (distance 0) is not its own neighbour
    k2, nn0 = ref.exact(x, w, rsid[:5] + 1)        # another id at the same position: distance 0 counts
    assert np.all(nn0 == 0)


def test_classes_order():
    base = {"outlier": True, "stable": True}
    good = {"num_selected_g_fov": "60", "unreliable_astrometry": "false", "unreliable_g_photometry": "false",
            "ipd_frac_multi_peak": "0", "phot_g_scanangle_sig24": "1", "phot_g_corr_ipd": "0.1",
            "phot_g_corr_exf": "0.0", "phot_variable_best_class": ""}
    m = "VADE_FAINT"
    assert search.classify({**base, "stable": False}, good, m)[0] == "unstable"
    assert search.classify(base, {**good, "unreliable_astrometry": "true"}, m)[0] == "excluded_astrometry"
    assert search.classify(base, None, m)[0] == "excluded_astrometry"
    assert search.classify(base, {**good, "num_selected_g_fov": "12"}, m)[0] == "artefact"
    assert search.classify(base, {**good, "phot_g_corr_ipd": "-0.99"}, m)[1] == ["ipd_correlated"]
    assert search.classify(base, {**good, "phot_variable_best_class": "ECL"}, m)[0] == "known_class"
    assert search.classify(base, {**good, "in_vari_microlensing": "true"}, m)[:3:2] == ("known_class", "microlensing")
    assert search.classify(base, good, m)[0] == "unexplained_by_pipeline"


def test_sky_zones():
    assert search.sky_zone(359.0, 2.0) == "bulge"
    assert search.sky_zone(280.5, -32.9) == "lmc"
    assert search.sky_zone(302.8, -44.3) == "smc"
    assert search.sky_zone(120.0, 1.0) == "plane"
    assert search.sky_zone(120.0, 40.0) == ""


def test_shard_packing():
    files = [{"region": r, "bytes": int(b * 1e6), "md5": "0" * 32}
             for r, b in [("000", 30), ("0010", 30), ("0011", 30), ("0012", 5), ("100", 100), ("101", 10)]]
    sh = vudata.make_shards(files, 50, 120)
    assert [s["key"] for s in sh] == ["vu-000-0010", "vu-0011-0012", "vu-100-101"]
    assert sum(len(s["spec"]["regions"]) for s in sh) == len(files)
    table = json.loads((ROOT / "shards.json").read_text(encoding="utf-8"))
    assert len(table) == EXPECTED["n_shards"]
    regions = [r for s in table.values() for r in s["regions"]]
    assert len(regions) == len(set(regions)) == 1788
    assert all(plan.SAFE_KEY.match(k) for k in table)


def test_full_fixture_run(tmp_path, refs):
    ans = search.run("fixture", FIX, None, tmp_path, "search", 1, refs)
    assert canonical.digest(tmp_path / "fixture.csv") == ans["digest"]
    assert not plan.check_shard(ans)
    # the fixture holds every outlier and control of the test shard, and a row's score depends only on the row
    # and the frozen reference, so the canonical output equals the test shard's
    assert ans["digest"] == EXPECTED["test_shard_digest"]
    assert ans["n_candidates"] == EXPECTED["test_shard_n_candidates"]
    ans2 = search.run("fixture", FIX, None, tmp_path / "again", "search", 1, refs)
    assert ans2["digest"] == ans["digest"]


def test_calibrate_mode(tmp_path, refs):
    ans = search.run("fixture", FIX, None, tmp_path, "calibrate", 1, refs)
    with open(tmp_path / "fixture.csv", encoding="utf-8") as f:
        head = f.readline().strip()
    assert head == "id,model,kind,edge,count"
    assert ans["digest"] == EXPECTED["fixture_calibrate_digest"]
