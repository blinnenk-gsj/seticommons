"""Offline tests for the ZTF grey-dip pipeline, on synthetic ZTF-like light curves. Run from the repository root
(python -m pytest searches/ztf-grey-dips/tests) or from the search folder (python -m pytest tests)."""
from __future__ import annotations

import csv
import gzip
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import search   # noqa: E402
import ztfdata   # noqa: E402
import completeness   # noqa: E402
import calibrate   # noqa: E402
import crossmatch   # noqa: E402
from opensetikit import canonical, sky   # noqa: E402
from opensetikit.plan import check_shard   # noqa: E402

KEY = "hpx6-28149"


@pytest.fixture(scope="module")
def shard():
    return completeness.synthetic_shard(n_stars=40, seed=7)


def _with_dip(curve, t0, dur, dg, dr):
    c, inside = completeness.inject_box(curve, t0, dur, dg, dr)
    return c, inside


def _dip_start(curve, dur):
    """A start time that puts several g/r visits inside a dip of `dur` days (deterministic)."""
    t = curve["t"]
    i = int(np.argmax([np.sum((t >= x) & (t <= x + dur)) for x in t[: len(t) // 2]]))
    return float(t[i]) - 0.01


def _score_one(curves, stars, sid, curve):
    cs = dict(curves)
    cs[sid] = curve
    rows = search.score_curves(cs, stars)
    return next(r for r in rows if r["source_id"] == sid), rows


# ------------------------------------------------------------------ science behaviour

def test_quiet_stars_have_no_candidates(shard):
    curves, stars = shard
    rows = search.score_curves(curves, stars)
    assert len(rows) == len(curves)
    assert not any(r["candidate"] for r in rows)


def test_grey_dip_is_found(shard):
    curves, stars = shard
    sid = sorted(curves)[3]
    t0 = _dip_start(curves[sid], 5.0)
    c, inside = _with_dip(curves[sid], t0, 5.0, 0.10, 0.10)
    r, rows = _score_one(curves, stars, sid, c)
    assert r["z_dip"] >= search.Z_CUT
    assert r["colour_class"] == "grey", r
    assert r["periodic"] is False and r["common_epoch"] is False and r["long_dip"] is False
    assert r["candidate"] is True
    assert abs(r["depth_ratio"] - 1.0) < 0.15 and abs(r["depth_r"] - 0.10) < 0.02
    assert r["t_start_mjd"] >= t0 and r["t_start_mjd"] + r["span_d"] <= t0 + 5.0
    assert [x["source_id"] for x in search.rank_candidates(rows)] == [sid]


def test_reddened_dip_is_rejected(shard):
    curves, stars = shard
    sid = sorted(curves)[3]
    t0 = _dip_start(curves[sid], 5.0)
    dg, dr = completeness.band_depths(0.10, search.K_DUST)     # R_V = 3.1 dust: g depth 0.137 for r depth 0.10
    assert abs(dg - 0.1366) < 1e-3
    c, _ = _with_dip(curves[sid], t0, 5.0, dg, dr)
    r, _ = _score_one(curves, stars, sid, c)
    assert r["z_dip"] >= search.Z_CUT
    assert r["colour_class"] == "red", r
    assert abs(r["depth_ratio"] - dg / dr) < 0.15
    assert r["candidate"] is False


def test_colour_test_numbers():
    """The decision table of colour_test on exact numbers (four g and four r epochs, all paired)."""
    t = np.array([0.0, 0.05, 1.0, 1.05, 2.0, 2.05, 3.0, 3.05])
    band = np.array([0, 1, 0, 1, 0, 1, 0, 1])
    s = np.full(8, 0.01)
    run = np.ones(8, dtype=bool)
    grey = search.colour_test(t, band, np.full(8, 0.10), s, run)
    assert grey["colour_class"] == "grey" and grey["n_pair_g"] == 4 and grey["n_pair_r"] == 4
    assert abs(grey["depth_ratio"] - 1.0) < 1e-12
    dg = float(search.dust_depth_g(0.10))
    dust = search.colour_test(t, band, np.where(band == 0, dg, 0.10), s, run)
    assert dust["colour_class"] == "red"
    blue = search.colour_test(t, band, np.where(band == 0, 0.0, 0.10), s, run)
    assert blue["colour_class"] == "blue"
    shallow = search.colour_test(t, band, np.full(8, 0.02), s, run)   # grey, but dust not excluded at 3 sigma
    assert shallow["colour_class"] == "untestable"
    only_r = search.colour_test(t, np.ones(8, dtype=np.int64), np.full(8, 0.1), s, run)
    assert only_r["colour_class"] == "single_band" and only_r["depth_g"] is None
    # g and r 1 d apart in a 1-d dip: the window is max(0.25 x 1 d, 3 h) = 6 h, so they do not pair
    far = search.colour_test(np.array([0.0, 1.0]), np.array([0, 1]), np.full(2, 0.1), np.full(2, 0.01),
                             np.ones(2, dtype=bool))
    assert far["colour_class"] == "unpaired" and far["n_pair_g"] == 0
    # 2 h apart in a 2-h dip: the 3-h minimum window pairs them
    near = search.colour_test(np.array([0.0, 2 / 24]), np.array([0, 1]), np.full(2, 0.1), np.full(2, 0.001),
                              np.ones(2, dtype=bool))
    assert near["n_pair_g"] == 1 and near["n_pair_r"] == 1


def test_periodic_eclipses_are_not_candidates(shard):
    """A near-equal eclipsing binary gives grey dips; the pre-registration classes it periodic, not a candidate."""
    curves, stars = shard
    sid = sorted(curves)[5]
    cur = curves[sid]
    P, w, depth = 2.7183, 0.30, 0.25
    phase = ((cur["t"] - cur["t"][0] + 0.5) % P)
    ecl = phase < w
    c = dict(cur)
    c["flux"] = cur["flux"] * np.where(ecl, 1.0 - depth, 1.0)
    c["ferr"] = cur["ferr"] * np.where(ecl, 1.0 - depth, 1.0)
    r, _ = _score_one(curves, stars, sid, c)
    assert r["z_dip"] >= search.Z_CUT
    assert r["n_dips"] >= 3
    assert r["periodic"] is True
    assert r["period_d"] is not None
    q = r["period_d"] / P                    # the fold may lock on a multiple or simple fraction of P
    assert any(abs(q * m - round(q * m)) < 0.01 * q * m and round(q * m) >= 1 for m in range(1, 7)), q
    assert r["candidate"] is False


def test_common_exposure_dip_is_rejected(shard):
    """A grey dip that half the shard's stars share in the same exposures is an artefact (clouds, calibration)."""
    curves, stars = shard
    sids = sorted(curves)
    t0 = _dip_start(curves[sids[0]], 2.0)
    cs = dict(curves)
    for sid in sids[: len(sids) // 2]:
        cs[sid], _ = completeness.inject_box(curves[sid], t0, 2.0, 0.15, 0.15)
    rows = search.score_curves(cs, stars)
    hit = [r for r in rows if r["source_id"] in sids[: len(sids) // 2] and r["z_dip"] and r["z_dip"] >= search.Z_CUT]
    assert hit
    assert all(r["common_epoch"] is True and not r["candidate"] for r in hit)


def test_slow_fade_is_not_a_dip(shard):
    curves, stars = shard
    sid = sorted(curves)[2]
    t0 = float(curves[sid]["t"][0]) + 10
    c, _ = _with_dip(curves[sid], t0, 150.0, 0.2, 0.2)
    r, _ = _score_one(curves, stars, sid, c)
    assert r["z_dip"] >= search.Z_CUT and r["long_dip"] is True and r["candidate"] is False


def test_known_variable_is_not_excluded(shard):
    curves, stars = shard
    sid = sorted(curves)[3]
    st = dict(stars)
    st[sid] = {**stars[sid], "phot_variable_best_class": "SOLAR_LIKE"}
    c, _ = _with_dip(curves[sid], _dip_start(curves[sid], 5.0), 5.0, 0.10, 0.10)
    cs = dict(curves)
    cs[sid] = c
    r = next(x for x in search.score_curves(cs, st) if x["source_id"] == sid)
    assert r["known_var"] is True and r["candidate"] is True


# ------------------------------------------------------------------ NaN handling and the canonical output

def _raw_csv(curve, ra, dec, mag0=15.0, extra_rows=()):
    """A ZTF API answer (CSV text) for a synthetic curve."""
    head = ("oid,expid,hjd,mjd,mag,magerr,catflags,filtercode,ra,dec,chi,sharp,filefracday,field,ccdid,qid,limitmag,"
            "magzp,magzprms,clrcoeff,clrcounc,exptime,airmass,programid")
    lines = [head]
    for i in range(len(curve["t"])):
        mag = mag0 - 2.5 * math.log10(float(curve["flux"][i]))
        merr = float(curve["ferr"][i] / curve["flux"][i]) / search.MAG_TO_FRAC
        fc = "zg" if curve["band"][i] == 0 else "zr"
        lines.append(f"{int(curve['oid'][i])},{int(curve['expid'][i])},0,{float(curve['t'][i])!r},{mag!r},{merr!r},0,{fc},{ra!r},"
                     f"{dec!r},1.0,0.0,0,600,0x3,0x2,20.5,26.3,0.02,0,0,30,1.2,1")
    lines += list(extra_rows)
    return "\n".join(lines) + "\n"


def _make_cache(folder: Path, curves, n=8, dip_sid=None):
    """A cache in the layout search.py reads: <key>.sample.csv and ztf_dr24/<source_id>.csv.gz."""
    spec = ztfdata.parse_key(KEY)
    rows = []
    for j, sid in enumerate(sorted(curves)[:n]):
        gid = spec["source_id_min"] + 1000 * (j + 1)
        ra, dec = spec["ra_centre"] + 0.01 * j, spec["dec_centre"]
        rows.append({"source_id": str(gid), "ra": repr(ra), "dec": repr(dec), "pmra": "", "pmdec": "",
                     "phot_g_mean_mag": "15.1", "bp_rp": "", "ruwe": "1.0", "phot_variable_best_class": "",
                     "eb_source_id": ""})
        cur = curves[sid]
        if sid == dip_sid:
            cur, _ = completeness.inject_box(cur, _dip_start(cur, 5.0), 5.0, 0.12, 0.12)
        t_0, oid0 = float(cur["t"][0]), int(cur["oid"][0])
        extra = [f"{oid0},1,0,{t_0 + 0.5!r},nan,0.01,0,zg,{ra!r},{dec!r},1,0,0,600,0x3,0x2,20.5,0,0,0,0,30,1,1",
                 f"{oid0},2,0,{t_0 + 0.6!r},14.0,,0,zr,{ra!r},{dec!r},1,0,0,600,0x3,0x2,20.5,0,0,0,0,30,1,1",
                 f"{oid0},3,0,{t_0 + 0.7!r},9.0,0.01,32768,zg,{ra!r},{dec!r},1,0,0,600,0x3,0x2,20.5,0,0,0,0,30,1,1",
                 f"77,4,0,{t_0 + 0.8!r},12.0,0.01,0,zg,{ra + 4 / 3600!r},{dec!r},1,0,0,600,0x3,0x2,20.5,0,0,0,0,30,1,1"]
        text = _raw_csv(cur, ra, dec, extra_rows=extra)
        p = ztfdata.cache_path(folder, gid)
        p.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(p, "wt", encoding="utf-8", newline="") as f:
            f.write(text)
    with open(folder / f"{KEY}.sample.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=search.SAMPLE_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return rows


def test_parse_and_clean_handle_nan_and_flags(shard, tmp_path):
    curves, _ = shard
    sid = sorted(curves)[0]
    rows = _make_cache(tmp_path, {sid: curves[sid]}, n=1)
    text = ztfdata.fetch_raw(int(rows[0]["source_id"]), 0, 0, tmp_path, offline=True)
    lc = ztfdata.parse_lc(text)
    assert np.isnan(lc["mag"]).sum() == 1 and np.isnan(lc["magerr"]).sum() == 1
    assert lc["ccdid"][0] == 3 and lc["qid"][0] == 2
    c, n_raw = search.clean_curve(lc, float(rows[0]["ra"]), float(rows[0]["dec"]))
    assert n_raw == len(curves[sid]["t"]) + 3          # the neighbour 4 arcsec away is not matched
    assert len(c["t"]) == len(curves[sid]["t"])        # NaN mag, empty magerr and flagged rows dropped
    assert np.all(np.isfinite(c["flux"])) and np.all(np.diff(c["t"]) >= 0)
    empty, n0 = search.clean_curve(ztfdata.parse_lc(text.splitlines()[0] + "\n"), 0.0, 0.0)
    assert empty is None and n0 == 0


def test_null_never_nan(shard, tmp_path):
    curves, stars = shard
    rows = search.score_curves(curves, stars)
    rows[0]["scatter_g"] = float("nan")                # a missing value must be written as null
    rows[1]["z_grey"] = float("inf")
    out = search.output_rows(rows)
    assert out[0]["scatter_g"] is None and out[1]["z_grey"] is None
    data = canonical.canonical_bytes(out, search.OUT_COLUMNS, id_key="source_id").decode()
    assert "nan" not in data and "inf" not in data
    assert search._f("nan") is None and search._f(None) is None and search._f("1.5") == 1.5


def test_digest_is_deterministic_offline(shard, tmp_path):
    curves, _ = shard
    cache = tmp_path / "cache"
    dip_sid = sorted(curves)[2]
    _make_cache(cache, curves, n=8, dip_sid=dip_sid)
    digests = []
    for out in ("a", "b"):
        assert search.main(["--shard", KEY, "--cache", str(cache), "--offline", "--source", "api",
                            "--out", str(tmp_path / out)]) == 0
        digests.append(canonical.digest(tmp_path / out / f"{KEY}.csv"))
    assert digests[0] == digests[1]
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert ans["digest"] == digests[0] and check_shard(ans) == []
    assert ans["n_candidates"] == 1 and ans["candidates"][0]["source_id"].startswith("gaia_dr4:")
    assert all(v is None or not (isinstance(v, float) and not math.isfinite(v)) for v in ans["candidates"][0].values())
    data = (tmp_path / "a" / f"{KEY}.csv").read_bytes()
    assert b"\r" not in data and b"nan" not in data
    with open(tmp_path / "a" / f"{KEY}.csv", newline="", encoding="utf-8") as f:
        got = list(csv.DictReader(f))
    assert list(got[0]) == search.OUT_COLUMNS and len(got) == 8
    # the order in which stars arrive does not change the bytes
    rows = search.score_curves(dict(reversed(list(curves.items()))), {})
    rows2 = search.score_curves(curves, {})
    assert canonical.canonical_bytes(search.output_rows(rows), search.OUT_COLUMNS, "source_id") == \
        canonical.canonical_bytes(search.output_rows(rows2), search.OUT_COLUMNS, "source_id")


def test_ranking_ties_break_by_id():
    rows = [{"source_id": 30, "z_dip": 20.0, "candidate": True}, {"source_id": 10, "z_dip": 20.0, "candidate": True},
            {"source_id": 20, "z_dip": 25.0, "candidate": True}, {"source_id": 5, "z_dip": 99.0, "candidate": False}]
    assert [r["source_id"] for r in search.rank_candidates(rows)] == [20, 10, 30]


# ------------------------------------------------------------------ shards, completeness, calibration, cross-match

def test_healpix_and_keys():
    for p in (0, 1, 777, 28149, 49151):
        ra, dec = ztfdata.pix2ang_nest(6, p)
        assert ztfdata.ang2pix_nest(6, ra, dec) == p
    # Gaia source_id -> level-6 pixel agrees with the position (checked against Gaia DR4 rows on 2026-12-07)
    spec = ztfdata.parse_key(KEY)
    assert ztfdata.ang2pix_nest(6, spec["ra_centre"], spec["dec_centre"]) == 28149
    assert (spec["source_id_min"], spec["source_id_max"]) == sky.source_id_range(6, 28149)
    assert 27 < spec["dec_centre"] < 28
    with pytest.raises(ValueError):
        ztfdata.parse_key("hpx6-1; rm -rf /")
    with pytest.raises(ValueError):
        ztfdata.parse_key("hpx5-10")
    url = ztfdata.lc_url(193.0, 27.0)
    assert url.startswith(ztfdata.IRSA_LC) and "COLLECTION=ztf_dr24" in url and "BANDNAME=g%2Cr" in url


def test_completeness_and_calibration_run(shard):
    curves, stars = shard
    grid, meta = completeness.run(curves, stars, n=12, depths=[0.2], durations=[5.0],
                                  colours={"grey": 1.0, "ism": search.K_DUST})
    g = next(c for c in grid if c["colour"] == "grey")
    d = next(c for c in grid if c["colour"] == "ism")
    assert g["candidate"] >= 0.5 * g["covered_2plus"] > 0
    assert d["candidate"] == 0
    lim = completeness.limits(grid, meta, 1e6, "x")
    assert lim[0]["fraction_upper95"] == pytest.approx(3.0 / (1e6 * g["fraction"]))
    res = calibrate.calibrate({k: curves[k] for k in sorted(curves)[:3]}, k=3)
    assert res["trials"] == 9 and res["by_z_cut"]["12.0"]["grey"] == 0
    assert abs(calibrate.poisson_upper(0) - 2.9957) < 1e-3


def test_sample_query_is_pinned():
    q = search.sample_adql(1, 2)
    assert "gaiadr4.gaia_source" in q and "BETWEEN 1 AND 2" in q and "ORDER BY g.source_id" in q
    assert f"BETWEEN {search.G_MIN} AND {search.G_MAX}" in q


def test_crossmatch_hook():
    ztf = [{"id": "11", "source_id": "gaia_dr4:11", "ra": 10.0, "dec": 20.0, "t_start_mjd": 60000.0,
            "t_end_mjd": 60003.0}]
    gaia = [{"id": "11", "ra": 10.0, "dec": 20.0, "t_start_tcb": 60001.0 - crossmatch.GAIA_TCB_TO_MJD,
             "span_d": 0.1},
            {"id": "12", "ra": 10.0, "dec": 20.0, "t_start_tcb": 61000.0 - crossmatch.GAIA_TCB_TO_MJD,
             "span_d": 0.1}]
    gaia.append({"id": "13", "ra": 11.0, "dec": 20.0, "t_start_tcb": 60001.0 - crossmatch.GAIA_TCB_TO_MJD,
                 "span_d": 0.1})                    # another star 0.94 deg away: no match
    m = crossmatch.match(ztf, gaia)
    assert [(x["ztf_id"], x["gaia_id"], x["possible_counterpart"]) for x in m] == [("11", "11", True), ("11", "12", False)]
    assert m[0]["same_source_id"] is True and m[1]["sep_arcsec"] < 1e-6 and m[0]["gap_d"] == 0.0


def test_crossmatch_tolerance_applies_once_to_the_gap():
    """Two 0.1-day events 1.9 days apart are not counterparts (the old rule padded each window by a day)."""
    z = [{"id": "7", "ra": 1.0, "dec": 1.0, "t_start_mjd": 60000.0, "t_end_mjd": 60000.1,
          "n_dips": 3, "baseline_d": 2000.0}]
    g = [{"id": "7", "ra": 1.0, "dec": 1.0, "t_start_tcb": 60002.0 - crossmatch.GAIA_TCB_TO_MJD, "span_d": 0.1}]
    m = crossmatch.match(z, g)[0]
    assert m["gap_d"] > 1.8 and m["possible_counterpart"] is False
    g[0]["t_start_tcb"] = 60000.8 - crossmatch.GAIA_TCB_TO_MJD
    m = crossmatch.match(z, g)[0]
    assert m["possible_counterpart"] is True and 0 < m["chance_coincidence"] < 0.01
