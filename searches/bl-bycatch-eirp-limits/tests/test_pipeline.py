"""Offline tests for the BL bycatch pipeline. Run from the search folder:  python -m pytest tests -q

The fixture (tests/fixtures/fx.inputs.json.gz) holds real inputs fetched on 2026-12-09 for a few names of the test
shard t60: their BL API file records, the headers of their high-resolution files and the Gaia DR4 cone results
(Gaia data: CC BY-NC 3.0 IGO). FIXTURE_DIGEST is the digest of the canonical output on it.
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

import search   # noqa: E402
import bldata   # noqa: E402
import completeness   # noqa: E402
import merge   # noqa: E402
import make_shards   # noqa: E402
from opensetikit import canonical   # noqa: E402
from opensetikit.plan import check_shard   # noqa: E402

FIX = HERE / "fixtures"
KEY = "fx"
FIXTURE_DIGEST = (FIX / "fx.digest").read_text().strip() if (FIX / "fx.digest").exists() else None


@pytest.fixture(scope="module")
def inputs():
    return search.load_inputs(FIX, KEY)


def test_digest_is_stable(tmp_path):
    for o in ("a", "b"):
        assert search.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path / o)]) == 0
    da = canonical.digest(tmp_path / "a" / f"{KEY}.csv")
    assert da == canonical.digest(tmp_path / "b" / f"{KEY}.csv")
    assert da == FIXTURE_DIGEST
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert check_shard(ans) == []
    with open(tmp_path / "a" / f"{KEY}.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == search.OUT_COLUMNS
    kinds = {r["row_type"] for r in rows}
    assert {"target", "pointing", "star"} <= kinds


def test_pointings_and_stars(inputs):
    rows, pts, _ = search.score_shard(inputs["names"], inputs["records"], inputs["headers"], inputs["cones"],
                                      search.load_published(), search.load_events())
    assert pts
    for p in pts:
        assert p["t_scan"] > 0 and p["chan_hz"] > 0 and p["lo"] < p["hi"]
    stars = [r for r in rows if r["row_type"] == "star"]
    assert stars
    for s in stars:
        assert 0 < s["beam_atten"] <= 1 and s["eirp_min_w"] > 0 and s["dist_pc"] > 0
        assert s["eirp_min_band_top_w"] >= s["eirp_min_w"] * (1 - 1e-9)
    ptg = {r["pointing"]: r for r in rows if r["row_type"] == "pointing"}
    for s in stars:
        p = ptg[s["pointing"]]
        assert s["offset_arcmin"] <= 0.75 * p["fwhm_arcmin"] + 1e-9


def test_radiometer_reproduces_price2020():
    # Price et al. 2020: GBT, S/N 10, SEFD 10 Jy, 2.79 Hz, 5-min scans, 50 pc -> EIRP_min 2.1e12 W
    e = search.eirp_min(50.0, search.flux_min(10.0, 10.0, 2.79, 300.0), 1.0)
    assert abs(e / 2.1e12 - 1) < 0.05
    assert abs(search.beam_response(0.5 * 8.4, 8.4) - 0.5) < 1e-12
    assert abs(search.fwhm_arcmin("GBT", 1500.0) - 8.4) < 1e-9


def test_names_and_status():
    assert search.base_name("HIP84709_S") == "HIP84709"
    assert search.base_name("G204.17-6.06_0001.0049") == "G204.17-6.06"
    assert search.base_name("0407-658_B12") == "0407-658"
    assert search.base_name("HIP25220_OFF") == "HIP25220"
    assert search.is_calibrator("CAL_3C286") and not search.is_calibrator("HIP1")
    pub = search.load_published()
    ra, dec = search._sexa("22:57:28", True), search._sexa("20:46:08", False)
    st = search.search_status("GBT", "L", "HIP113357", [57388.954977 + 0.01], pub, ra, dec)
    assert st[0] == "published" and st[2] == 10.0
    # the OFF position of the same cadence (0.5 deg away) is not published
    assert search.search_status("GBT", "L", "HIP113357_OFF", [57388.96], pub, ra, dec + 0.5)[0] == "unsearched"
    assert search.search_status("GBT", "L", "HIP113357", [57388.954977 + 0.2], pub)[0] == "unsearched"
    assert search.search_status("GBT", "S", "HIP113357", [57388.96], pub)[0] == "unsearched"


def test_bands():
    assert search.band_of("GBT", 1500, False) == "L" and search.band_of("GBT", 2250, False) == "S"
    assert search.band_of("GBT", 6000, False) == "C" and search.band_of("GBT", 9375, False) == "X"
    assert search.band_of("Parkes", 1382, False) == "21cm" and search.band_of("Parkes", 3000, False) == "10cm"
    assert search.band_of("Parkes", 1382, True) == "UWL" and search.band_of("GBT", 20000, False) == "other"


def test_shards_partition_the_target_list():
    shards = make_shards.make()
    names = [n for n in json.loads(make_shards.TARGETS.read_text(encoding="utf-8")) if n]
    allnames = [n for s in shards.values() for n in s["names"]]
    assert sorted(allnames) == sorted(names) and len(names) == 12086
    assert len(shards["t60"]["names"]) == 60 and shards["t60"]["names"][0] == "G284.08-3.44"
    on_disk = json.loads((ROOT / "shards.json").read_text(encoding="utf-8"))
    assert on_disk == shards


def test_sigproc_angles_and_header_guard(monkeypatch):
    assert abs(bldata._sigproc_angle(123015.0) - 12.5041666) < 1e-6
    assert abs(bldata._sigproc_angle(-593000.0) + 59.5) < 1e-9
    # the header reader never fetches more than MAX_HEADER_BLOCKS blocks (here 1: no network is touched)
    monkeypatch.setattr(bldata, "MAX_HEADER_BLOCKS", 1)
    rf = bldata._RangeFile("http://invalid.invalid/x", b"x" * bldata.HEADER_BYTES, 10 * bldata.HEADER_BYTES)
    rf.seek(5)
    assert rf.read(10) == b"x" * 10
    with pytest.raises(OSError):
        rf.read(bldata.HEADER_BYTES)


def test_geometry_injection_and_merge(inputs, tmp_path):
    pts = search.build_pointings(inputs["records"], inputs["headers"])
    gi = completeness.geometry_injection(pts, n_per=50)
    assert gi["injected_inside"] > 0 and gi["max_relative_error"] < 1e-9
    search.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path)])
    merge.main([str(tmp_path / f"{KEY}.csv"), "-o", str(tmp_path / "m")])
    lim = json.loads((tmp_path / "m_limits.json").read_text(encoding="utf-8"))
    assert lim["distinct_stars"] > 0 and lim["names"] == len(inputs["names"])
    assert math.isclose(3.0 / 0.5 / 100, 0.06)


def test_file_products():
    assert search.file_product("u/guppi_58326_46419_845469_G13.88+6.26_0001.0000.h5") == "hires"
    assert search.file_product("u/spliced_blc30_guppi_58254_14681_CVnII_0055.gpuspec.8.0001.h5") == "other"
    assert search.file_product("u/Parkes_57957_67364_HIP111960_R_fine.h5") == "hires"
    assert search.file_product("u/Parkes_57983_56434_HIP111960_R_mid.h5") == "other"
    assert search.file_product("u/blc01_HIP14587_R_2019-05-25T23:01:56.000.fil") == "unknown"


def test_answer_limits_match_csv_limits(inputs, tmp_path):
    # merging limit_counts from the shard answer gives the same star counts as merging the canonical CSV
    search.main(["--shard", KEY, "--input", str(FIX), "--out", str(tmp_path)])
    merge.main([str(tmp_path / f"{KEY}.csv"), "-o", str(tmp_path / "c")])
    merge.main(["--answers", str(tmp_path / f"{KEY}.answer.json"), "-o", str(tmp_path / "a")])
    c = json.loads((tmp_path / "c_limits.json").read_text(encoding="utf-8"))["limits"]
    a = json.loads((tmp_path / "a_limits.json").read_text(encoding="utf-8"))["limits"]
    assert a
    for scope, by_status in a.items():
        for status, by_set in by_status.items():
            for which, entry in by_set.items():
                assert [x["n_stars"] for x in entry["limits"]] == \
                       [x["n_stars"] for x in c[scope][status][which]["limits"]]


def test_pointing_audit_corrections():
    """Amendment 2026-12-10: the audit's table undoes the sign-conversion errors of southern records."""
    table = search.load_corrections()
    # HIP 78353 (true Dec -08:15:11) is recorded at -8.42472 on GBT S band (mechanism B)
    hits = [(u, v) for u, v in table.items() if "HIP78353" in u and v[1] == "B"]
    assert hits
    for u, (dec, mech) in hits:
        assert abs(dec - (-(8 + 15 / 60 + 11 / 3600))) < 1 / 60
    u, (dec, _) = hits[0]
    rec = {"url": u, "telescope": "GBT", "ra": 239.97, "decl": -8.42472, "mjd": 57902.17}
    hdr = {"src_ra": 239.97, "src_dec": -8.42472}
    r, h, mech, note = search.corrected(rec, hdr)
    assert (mech, note) == ("B", "") and r["decl"] == dec and h["src_dec"] == dec
    # an unlisted southern record inside the audit window is flagged; outside it, or northern, it is not
    base = {"url": "x", "telescope": "Parkes", "ra": 10.0, "decl": -30.0, "mjd": 58000.0}
    assert search.corrected(base, {})[3] == "unverified"
    assert search.corrected(dict(base, mjd=57000.0), {})[3] == ""
    assert search.corrected(dict(base, decl=30.0), {})[3] == ""
