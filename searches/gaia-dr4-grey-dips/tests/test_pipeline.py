"""Offline tests for the Gaia DR4 grey-dip pipeline. Run from the search folder:  python -m pytest tests -q

The fixture (tests/fixtures/ep-0102-001-003.*) holds real Gaia DR4 rows: the per-transit photometry and the
gaia_source sample rows of 42 stars of the test shard (14 with the strongest dips, 26 quiet stars spread over
magnitude, 2 that fail the transit-count cut), fetched on 2026-12-07. Gaia data: CC BY-NC 3.0 IGO.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

pytest.importorskip("numpy")
import search   # noqa: E402
import dr4data   # noqa: E402
import calibrate   # noqa: E402
import completeness   # noqa: E402
from opensetikit import canonical, sky   # noqa: E402

FIX = HERE / "fixtures"
KEY = "ep-0102-001-003"
FIXTURE_DIGEST = "d2163546a0d11c37f819cf565f195b412f8ea7f8e1e658f66d98809f432e67b5"


@pytest.fixture(scope="module")
def inputs():
    return search.load_inputs(FIX, KEY)


def test_key_and_region():
    spec = dr4data.parse_key(KEY)
    assert (spec["healpix_level"], spec["healpix_pixel"]) == (3, 18)
    assert spec["path"] == "data/region=0102/sector_001/EpochPhotometry_0102_001_003.parquet"
    # the file's footer range (read from the CDN on 2026-12-07) lies inside its HEALPix region
    assert spec["region_source_id_min"] <= 163708416563752192 <= 164444062858638848 <= spec["region_source_id_max"]
    assert dr4data.region_pixel("B333") == (3, 767)
    assert sky.source_id_range(3, 767)[1] == 12 * 4 ** 12 * 2 ** 35 - 1
    assert dr4data.shard_key("./data/region=B333/sector_001/EpochPhotometry_B333_001_013.parquet") == "ep-B333-001-013"
    with pytest.raises(ValueError):
        dr4data.parse_key("ep-0102-001-003; rm -rf /")


def test_fixture_digest_is_stable(inputs, tmp_path):
    for out in ("a", "b"):
        assert search.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path / out)]) == 0
    da = canonical.digest(tmp_path / "a" / f"{KEY}.csv")
    assert da == canonical.digest(tmp_path / "b" / f"{KEY}.csv") == FIXTURE_DIGEST
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    from opensetikit.plan import check_shard
    assert check_shard(ans) == []
    with open(tmp_path / "a" / f"{KEY}.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == search.OUT_COLUMNS
    assert len(rows) == 40


def test_known_eclipsers_are_not_candidates(inputs):
    lc, sample = inputs
    rows = search.score_shard(lc, sample)
    deep = [r for r in rows if r["z_dip"] is not None and r["z_dip"] >= search.Z_CUT and r["colour_class"] == "grey"]
    assert deep, "the fixture contains grey eclipses of catalogued eclipsing binaries"
    assert all(r["known_var"] and not r["candidate"] for r in deep)
    assert any(r["periodic"] for r in deep)       # the fold test recognises at least one of them on its own


def _quiet_bright(inputs):
    lc, sample = inputs
    rows, ctx, curves = search.score_shard(lc, sample, return_context=True)
    stars = {int(s["source_id"]): s for s in sample}
    q = [r for r in rows if r["z_dip"] is None and not r["known_var"]]
    sid = min(q, key=lambda r: r["phot_g_mean_mag"])["source_id"]
    t, bands = curves[sid]
    # a 2-day window around the densest visit (most transits within 2 days)
    i = int(np.argmax([np.sum((t >= x) & (t <= x + 2.0)) for x in t]))
    inside = (t >= t[i]) & (t <= t[i] + 2.0)
    return sid, stars[sid], t, bands, inside, ctx


@pytest.mark.parametrize("beta, expect", [(0.0, "grey"), (1.2, "red")])
def test_injected_dip_colour(inputs, beta, expect):
    sid, star, t, bands, inside, ctx = _quiet_bright(inputs)
    assert inside.sum() >= 3
    bd = completeness.band_depths(0.10, beta)
    nb = {b: (f * np.where(inside, 1 - bd[b], 1.0), e) for b, (f, e) in bands.items()}
    r = search.analyse_star(t, nb, search.star_mags(star))
    ctx.judge(r, sid)
    assert r["z_dip"] >= search.Z_CUT
    assert r["colour_class"] == expect
    assert search.is_candidate(r, False) == (expect == "grey")
    assert abs(r["depth_g"] - 0.10) < 0.01


def test_g_only_artefact_is_rejected(inputs):
    sid, star, t, bands, inside, ctx = _quiet_bright(inputs)
    nb = dict(bands)
    f, e = bands["g"]
    nb["g"] = (f * np.where(inside, 0.9, 1.0), e)      # dip in G only: BP and RP unchanged
    r = search.analyse_star(t, nb, search.star_mags(star))
    assert r["colour_class"] == "g_only" and not search.is_candidate(r, False)


def test_scrambling_and_helpers(inputs):
    lc, sample = inputs
    res = calibrate.calibrate(lc, sample, k=20)
    assert res["brute_force"]["trials"] == 20 * res["stars"]
    assert abs(calibrate.poisson_upper(0) - 2.9957) < 1e-3
    assert search.poisson_sf(0, 3.0) == 1.0 and abs(search.poisson_sf(1, 3.0) - (1 - np.exp(-3))) < 1e-12
    assert completeness.band_depths(0.1, 0.0) == {"g": 0.1, "bp": 0.1, "rp": 0.1}
    d = completeness.band_depths(0.1, 1.2)
    assert d["bp"] > d["g"] > d["rp"] and abs(d["g"] - 0.1) < 1e-12


def test_sample_query_is_pinned():
    q = search.sample_adql(1, 2)
    assert "gaiadr4.gaia_source" in q and "BETWEEN 1 AND 2" in q and "ORDER BY g.source_id" in q
    assert f"BETWEEN {search.G_MIN} AND {search.G_MAX}" in q


# ---- fixes of 2026-12-09 (shared-pipeline issues f1-pi-duplicate-transits and f1-pi-trimmed-af-windows)

def _with_rows(lc: dict, extra: dict) -> dict:
    return {c: np.concatenate([v, np.asarray(extra[c], dtype=v.dtype)]) for c, v in lc.items()}


def _low_transit(inputs):
    """A good transit of a quiet bright star, made 30% low in G, BP and RP (grey), as an extra row."""
    lc, sample = inputs
    sid, star, t, bands, inside, ctx = _quiet_bright(inputs)
    i = int(np.nonzero((lc["source_id"] == sid) & search.good_transits(lc))[0][len(t) // 2])
    row = {c: [lc[c][i]] for c in lc}
    tt = float(lc["g_obs_time"][i]) + 0.5 * search.GAP_MAX   # in a gap, so it is its own visit
    row["g_obs_time"] = [tt]
    for b in ("g", "bp", "rp"):
        row[f"{b}_flux"] = [lc[f"{b}_flux"][i] * 0.7]
    return sid, row


def test_duplicate_transit_is_not_a_two_transit_dip(inputs):
    lc, sample = inputs
    sid, row = _low_transit(inputs)
    one = search.score_shard(_with_rows(lc, row), sample)
    r1 = next(r for r in one if r["source_id"] == sid)
    assert r1["z_dip"] is None                         # a single low transit is no dip
    dup = {c: list(v) for c, v in row.items()}
    dup["g_obs_time"] = [row["g_obs_time"][0] + 1e-12]  # the same transit recorded twice, as in the bulk files
    dup["g_flux"] = [row["g_flux"][0] * 1.001]
    two = search.score_shard(_with_rows(_with_rows(lc, row), dup), sample)
    r2 = next(r for r in two if r["source_id"] == sid)
    assert r2["z_dip"] is None and r2["n_good"] == r1["n_good"]
    # a real second transit 106.5 minutes later (the other field of view) does make a dip
    fov = {c: list(v) for c, v in row.items()}
    fov["g_obs_time"] = [row["g_obs_time"][0] + 106.5 / 1440]
    three = search.score_shard(_with_rows(_with_rows(lc, row), fov), sample)
    r3 = next(r for r in three if r["source_id"] == sid)
    assert r3["n_dip"] == 2 and r3["colour_class"] == "grey" and r3["n_good"] == r1["n_good"] + 1


def test_drop_duplicates_keeps_the_first_of_each_group():
    sid = np.array([1, 1, 1, 1, 2, 2])
    t = np.array([0.0, 1e-12, 0.074, 5.0, 5.0, 5.0 + 1e-9])
    assert search.drop_duplicates(sid, t).tolist() == [True, False, True, True, True, False]


def test_trimmed_af_window_transits_are_rejected(inputs):
    lc, _ = inputs
    ok = search.good_transits(lc)
    i = int(np.nonzero(ok)[0][0])
    flagged = {c: v.copy() for c, v in lc.items()}
    flagged["transit_acq_flags"][i] |= 1 << 12
    assert not search.good_transits(flagged)[i]
    flagged["transit_acq_flags"][i] = lc["transit_acq_flags"][i] | (1 << 4)   # an ordinary bit stays good
    assert search.good_transits(flagged)[i]


# ---- calibration phase (preregistration.md: 200 shards, 1000 shuffles, catalogued variables included)

def test_calibration_shard_mode(tmp_path):
    from opensetikit.plan import check_shard
    for out in ("a", "b"):
        calibrate.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path / out)])
    ans = json.loads((tmp_path / "a" / f"{KEY}.calibration.answer.json").read_text(encoding="utf-8"))
    assert check_shard(ans) == []
    assert ans["n_candidates"] == 0 and ans["candidates"] == []
    assert ans["digest"] == canonical.digest(tmp_path / "b" / f"{KEY}.calibration.csv")   # deterministic
    sm = ans["summary"]
    assert len(sm) <= 40 and all(isinstance(v, int) for v in sm.values())
    assert sm["trials"] == calibrate.CAL_SHUFFLES * sm["stars"] and sm["stars"] == 40
    assert sm["stars_known_var"] > 0                    # variables are scrambled too
    assert sm["grey_z12"] >= sm["grey_z15"] >= sm["grey_z20"] >= sm["grey_z30"] >= 0
    assert sm["trials_nonvar"] == calibrate.CAL_SHUFFLES * (sm["stars"] - sm["stars_known_var"])
    with open(tmp_path / "a" / f"{KEY}.calibration.csv", newline="", encoding="utf-8") as f:
        assert list(next(csv.reader(f))) == calibrate.CAL_COLUMNS


def test_calibration_keys_follow_the_preregistration():
    keys = json.loads((ROOT / "shards.json").read_text(encoding="utf-8"))
    cal = calibrate.calibration_keys(keys)
    ks = sorted(keys)
    assert len(ks) == 33470 and len(cal) == 200 and len(set(cal)) == 200
    assert cal[0] == ks[0] and cal[1] == ks[167] and cal[-1] == ks[33233]


def test_pool_applies_the_z_cut_rule():
    def rows(n, grey):   # n shards of 3e6 trials each, grey false dips at Z >= 12, 15, 20, 30
        s = {"stars": 3000, "trials": 3_000_000, "trials_nonvar": 2_400_000,
             **{f"grey_z{c}": g for c, g in zip(calibrate.ZCUTS, grey)},
             **{f"grey_z{c}_nonvar": 0 for c in calibrate.ZCUTS}}
        return [{"key": f"k{i}", "status": "consensus", "summary": s} for i in range(n)]
    p = calibrate.pool(rows(200, (0, 0, 0, 0)))          # 6e8 trials, none grey: 5e-9 < 1e-8
    assert p["z_cut"] == 12 and p["target_met"] and not p["z_cut_changes"] and "warning" not in p
    one = rows(200, (0, 0, 0, 0))
    one[0] = {**one[0], "summary": {**one[0]["summary"], "grey_z12": 3, "grey_z15": 0}}
    p = calibrate.pool(one)
    assert p["z_cut"] == 15 and p["z_cut_changes"] and "Z_CUT becomes 15" in p["note"]
    p = calibrate.pool(rows(200, (5, 5, 5, 5)))
    assert p["z_cut"] == 12 and not p["target_met"] and p["expected_false_grey_dips_full_search"] > 0
    assert p["target_met_if_variables_excluded"] and "caution" in p
    p = calibrate.pool(rows(150, (0, 0, 0, 0)) + [{"key": "x", "status": "no_consensus", "summary": None}])
    assert p["shards_pooled"] == 150 and p["shards_not_usable"] == ["x"] and "warning" in p
    assert abs(calibrate.poisson_upper(2217) - 2296.03) < 0.1   # no underflow for large counts
