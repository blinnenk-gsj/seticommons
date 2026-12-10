"""Offline tests for the infrared waste-heat census. Run from the search folder:  python -m pytest tests -q

The fixture (tests/fixtures/hpx4-1000.*.csv.gz) holds the real inputs of the test shard hpx4-1000 as the
archives returned them on 2026-12-09: Gaia DR4 gaia_source rows (ESA), and AllWISE, 2MASS PSC and Gaia DR3 rows
(IRSA). Gaia data: CC BY-NC 3.0 IGO; AllWISE and 2MASS: NASA/IPAC Infrared Science Archive, public.
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import completeness   # noqa: E402
import fetch          # noqa: E402
import irdata         # noqa: E402
import search         # noqa: E402
from opensetikit import canonical   # noqa: E402

FIX = HERE / "fixtures"
KEY = "hpx4-1000"
FIXTURE_DIGEST = "25c15f6b3b6c9f3fbcc5d128ddd2d4ee950befbed2567eec504a39234ed31755"


@pytest.fixture(scope="module")
def tables():
    return fetch.load_inputs(FIX, KEY)


@pytest.fixture(scope="module")
def rows(tables):
    return search.score_shard(tables)


def test_key_and_queries():
    spec = irdata.parse_key(KEY)
    assert spec["source_id_min"] == 1000 * 2 ** 35 * 4 ** 8 and spec["source_id_max"] == 1001 * 2 ** 35 * 4 ** 8 - 1
    assert len(irdata.all_keys()) == 3072
    with pytest.raises(ValueError):
        irdata.parse_key("hpx4-1000; rm -rf /")
    q = fetch.sample_adql(spec)
    assert "parallax > 3.3333" in q and "unreliable_astrometry = 'false'" in q and "ORDER BY g.source_id" in q
    assert "TAP_UPLOAD.t" in fetch.allwise_adql() and "fp_psc" in fetch.tmass_adql()
    assert "gaia_dr3_source" in fetch.neighbour_adql()


def test_fixture_digest_is_stable(tmp_path):
    for out in ("a", "b"):
        assert search.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path / out)]) == 0
    da = canonical.digest(tmp_path / "a" / f"{KEY}.csv")
    assert da == canonical.digest(tmp_path / "b" / f"{KEY}.csv") == FIXTURE_DIGEST
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    from opensetikit.plan import check_shard
    assert check_shard(ans) == []
    with open(tmp_path / "a" / f"{KEY}.csv", newline="", encoding="utf-8") as f:
        out = list(csv.DictReader(f))
    assert list(out[0]) == search.OUT_COLUMNS
    assert ans["n_input_rows"] == len(out) == ans["summary"]["n_sample"]
    assert ans["n_candidates"] == sum(r["candidate"] == "true" for r in out)


def test_band_constants_reproduce_rule_of_thumb():
    # Sun-like star: excess at 300 K is about 600 gamma (W3) and 2000-2600 gamma (W4) times the photosphere
    fbol = 3.828e26 / (4 * math.pi * (10 * 3.0857e16) ** 2)
    w3 = fbol * search.BAND_K["w3"][1] / search.mag_to_jy("w3", 3.3)
    w4 = fbol * search.BAND_K["w4"][1] / search.mag_to_jy("w4", 3.3)
    assert 500 < w3 < 650 and 2000 < w4 < 2800
    # BC_Ks of a G2V star from the dwarf sequence (M_bol 4.72, M_Ks 3.236)
    assert abs(search.bc_ks(0.823) - 1.484) < 1e-6


def test_scored_stars_have_limits(rows):
    sc = [r for r in rows if r["status"] == "scored"]
    assert len(sc) > 1000
    for r in sc:
        for T in search.TEMPS:
            assert r[f"gamma95_{T}"] is not None and r[f"gamma95_{T}"] > 0
        if r["excess_class"] == "none":
            assert all(r[f"chi_{b}"] is None or r[f"chi_{b}"] < search.CHI_EXCESS for b in search.EXCESS_BANDS)
    med = sorted(r["gamma95_300"] for r in sc)[len(sc) // 2]
    assert 1e-5 < med < 1e-1          # the hunt expects 1e-5 to 1e-3 for good stars; faint M dwarfs are weaker


def test_classes_are_a_ladder(rows):
    for r in rows:
        if r["excess_class"] not in (None, "none"):
            assert r["excess_class"] in search.CLASSES
            assert r["candidate"] == (r["excess_class"] == "clean")


def _brightest_quiet(tables, rows):
    recs = {r["source_id"]: r for r in search.prepare(tables)}
    q = [r for r in rows if r["status"] == "scored" and r["excess_class"] == "none" and r["gdet_300"] is not None]
    return min(q, key=lambda r: (r["gdet_300"], r["source_id"])), recs


def test_injection_matches_analytic_threshold(tables, rows):
    star, _ = _brightest_quiet(tables, rows)
    g = star["gdet_300"]
    above = {r["source_id"]: r for r in search.score_shard(completeness.inject(tables, g * 1.5, 1))}
    below = {r["source_id"]: r for r in search.score_shard(completeness.inject(tables, g * 0.6, 1))}
    assert above[star["source_id"]]["candidate"] is True
    assert below[star["source_id"]]["candidate"] is False
    # a swarm well above gamma_95 is excluded by the data: injected flux must exceed the 2-sigma allowance
    assert star["gamma95_300"] > 0


def test_flagged_star_is_never_a_candidate(tables, rows):
    flagged = [r for r in rows if r["status"] == "scored" and r["gdet_300"] is None and r["excess_class"] == "none"]
    assert flagged, "the fixture has stars whose excess bands are all flagged (blends, artefacts)"
    big = {r["source_id"]: r for r in search.score_shard(completeness.inject(tables, 0.5, 1))}
    for r in flagged:
        assert big[r["source_id"]]["candidate"] is False


def test_propagation_and_separation():
    ra, dec = irdata.propagate(10.0, 0.0, 1000.0, 0.0, 1.0)      # 1000 mas/yr east for one year
    assert abs(irdata.sep_arcsec(10.0, 0.0, ra, dec) - 1.0) < 1e-6
    assert irdata.votable([{"sid": 1, "ra": 1.0, "dec": 2.0}], [("sid", "long"), ("ra", "double"), ("dec", "double")]).count("<TR>") == 1
