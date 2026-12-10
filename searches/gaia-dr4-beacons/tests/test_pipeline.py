"""Offline tests: python -m pytest tests -q (from the search folder). The fixture is 55 real Gaia DR4 sources of
the test shard cc-0102-001-003 (per-CCD rows and their short-timescale rows), 233 kB; Gaia data licence."""
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import dr4data   # noqa: E402
import search   # noqa: E402
from opensetikit import canonical   # noqa: E402

FIX = HERE / "tests" / "fixtures"
KEY = "cc-0102-001-003"
FIXTURE_DIGEST = "4f316b9efc6f14bc2f08a65f7634de9a0a1c06305c45a9458548b8adcad443c0"
CANDIDATE = 170408569843874176


@pytest.fixture(scope="module")
def rows():
    lc, vst, _ = search.load_inputs(FIX, KEY)
    return search.score_shard(lc, vst)


def test_keys_decode():
    p = dr4data.parse_key(KEY)
    assert p["region"] == "0102" and p["healpix_level"] == 3 and p["healpix_pixel"] == 18
    assert p["url"].endswith("region=0102/sector_001/EpochPhotometryCcdGoldenSample_0102_001_003.parquet")
    assert dr4data.shard_key("./data/region=0102/sector_001/EpochPhotometryCcdGoldenSample_0102_001_003.parquet") == KEY
    with pytest.raises(ValueError):
        dr4data.parse_key("ep-0102-001-003")


def test_shards_file_covers_all_files():
    table = json.loads((HERE / "shards.json").read_text(encoding="utf-8"))
    assert len(table) == 5225 and KEY in table
    assert table[KEY]["next"] is None and table["cc-0102-001-001"]["next"] == "cc-0102-001-002"


def test_interval_first_and_last_file():
    lo, hi = search.interval(KEY, {"next": None}, 169249409710612992)
    assert lo == 169249409710612992 and hi == dr4data.parse_key(KEY)["region_source_id_max"]
    lo1, _ = search.interval("cc-0102-001-001", {"next": None}, 10**17 * 17)
    assert lo1 == dr4data.parse_key("cc-0102-001-001")["region_source_id_min"]


def test_grouped_median():
    g = np.array([0, 0, 0, 1, 1, 2])
    x = np.array([3.0, 1.0, 2.0, 5.0, np.nan, np.nan])
    m = search.grouped_median(g, x, 4)
    assert m[0] == 2.0 and m[1] == 5.0 and np.isnan(m[2]) and np.isnan(m[3])


def test_run_events_classes():
    z = np.zeros((4, 9))
    z[0, 3] = 9                 # single CCD
    z[1, 2:4] = [6, 5]          # flash of 2, min 5
    z[2, 0:5] = 8               # broad (5 CCDs)
    z[3, 6:9] = [7, 4.5, 9]     # flash of 3 at the edge, min 4.5
    best, cnt = search.run_events(z, +1.0)
    assert best["single"][0][0] == 9 and best["flash"][0][0] == 0
    assert best["flash"][0][1] == 5 and best["flash"][1][1] == 2 and best["flash"][2][1] == 2
    assert best["broad"][0][2] == 8 and best["flash"][0][2] == 0
    assert best["flash"][0][3] == 4.5 and best["flash"][1][3] == 3 and best["flash"][2][3] == 6
    neg, _ = search.run_events(-z, -1.0)
    assert neg["flash"][0][1] == 5


def test_aliases_and_score():
    assert search.is_alias(8.02) and search.is_alias(13.53) and search.is_alias(27.04)
    assert not search.is_alias(10.0) and not search.is_alias(None)
    assert search.tau_min("(0.176, 0.0426)") == pytest.approx(0.0426)
    s = search.catalogue_score(0.1, 0.1, 1.0, False)
    assert s == pytest.approx(1.0)
    assert search.catalogue_score(0.1, 0.1, 1.0, True) == pytest.approx(0.0)


def test_binomial_and_pulse_train():
    assert search.binom_sf(0, 10, 0.1) == 1.0
    assert search.binom_sf(1, 10, 0.1) == pytest.approx(1 - 0.9 ** 10)
    f = 20.0                                         # c/d
    t_samp = np.sort(np.random.default_rng(3).random(700) * 2000.0)
    ev = np.array([100.0, 377.0, 1210.0, 1555.0]) / f + 0.3 / f    # four events at the same phase
    z, ff, k = search.pulse_train(ev, t_samp, f)
    assert k == 4 and ff == pytest.approx(f) and z > 2


def test_control_hash_is_fixed():
    ids = np.arange(10**15, 10**15 + 100000, dtype=np.int64)
    frac = search.is_control(ids).mean()
    assert 0.09 < frac < 0.11
    assert search.is_control(np.array([CANDIDATE]))[0] == search.is_control(np.array([CANDIDATE]))[0]


def test_fixture_rows_and_candidate(rows):
    by = {r["source_id"]: r for r in rows}
    c = by[CANDIDATE]
    assert c["role"] == "vst" and c["candidate"] and c["candidate_type"] == "flash"
    assert c["flash_len"] == 2 and c["flash_ccd"] == 8 and c["z_flash"] > search.Z_SINGLE
    assert sum(r["candidate"] for r in rows) == 1
    assert all(r["role"] in ("vst", "control") for r in rows)


def test_canonical_digest_is_stable(rows, tmp_path):
    d = canonical.write_canonical(tmp_path / "a.csv", rows, search.OUT_COLUMNS, id_key="source_id")
    assert d == FIXTURE_DIGEST


def test_cli_offline(tmp_path):
    r = subprocess.run([sys.executable, str(HERE / "search.py"), "--shard", KEY, "--input", str(FIX),
                        "--out", str(tmp_path)], cwd=HERE, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    ans = json.loads((tmp_path / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert ans["digest"] == FIXTURE_DIGEST and ans["n_candidates"] == 1
    assert ans["candidates"][0]["id"] == str(CANDIDATE)
    assert ans["candidates"][0]["flash_time_tcb"].count(".") == 1
    r2 = subprocess.run([sys.executable, str(HERE / "search.py"), "--shard", KEY, "--input", str(FIX),
                         "--out", str(tmp_path / "cal"), "--calibration"], cwd=HERE, capture_output=True, text=True)
    cal = json.loads((tmp_path / "cal" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert cal["digest"] == FIXTURE_DIGEST and cal["n_candidates"] == 0
    assert math.isfinite(cal["runtime_s"])
