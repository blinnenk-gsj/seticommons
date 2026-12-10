"""Tests of the bulk (Parquet) path on synthetic ZTF DR24-like files built in memory: g/r object pairing, Gaia
matching, exposure ids, the shard list rule, the de-duplication rule and an offline end-to-end run.
Skipped when pyarrow is not installed."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import completeness   # noqa: E402
import search   # noqa: E402
import ztfdata   # noqa: E402
from opensetikit import canonical   # noqa: E402
from opensetikit.plan import check_shard   # noqa: E402

KEY = "ztf000626-c12"
RA0, DEC0 = 193.36, 27.28


def _table(objs: list[dict]) -> "pa.Table":
    """objs: {objectid, filterid, ra, dec, hmjd, mag, magerr, catflags} -> a table with the DR24 Parquet schema."""
    return pa.table({
        "objectid": pa.array([o["objectid"] for o in objs], pa.int64()),
        "filterid": pa.array([o["filterid"] for o in objs], pa.int8()),
        "fieldid": pa.array([626] * len(objs), pa.int16()),
        "rcid": pa.array([44] * len(objs), pa.int8()),
        "objra": pa.array([o["ra"] for o in objs], pa.float32()),
        "objdec": pa.array([o["dec"] for o in objs], pa.float32()),
        "nepochs": pa.array([len(o["hmjd"]) for o in objs], pa.int64()),
        "hmjd": pa.array([list(map(float, o["hmjd"])) for o in objs], pa.list_(pa.float64())),
        "mag": pa.array([list(map(float, o["mag"])) for o in objs], pa.list_(pa.float32())),
        "magerr": pa.array([list(map(float, o["magerr"])) for o in objs], pa.list_(pa.float32())),
        "clrcoeff": pa.array([[0.0] * len(o["hmjd"]) for o in objs], pa.list_(pa.float32())),
        "catflags": pa.array([list(map(int, o["catflags"])) for o in objs], pa.list_(pa.int32())),
    })


def _objects_from_curve(curve, k, ra, dec, dra_r=0.3):
    """A g and an r object for one synthetic star (the r object dra_r arcsec east of the g object)."""
    out = []
    for b, fid in ((0, 1), (1, 2)):
        m = curve["band"] == b
        mag = 15.0 - 2.5 * np.log10(curve["flux"][m])
        merr = curve["ferr"][m] / curve["flux"][m] / search.MAG_TO_FRAC
        cf = np.zeros(m.sum(), dtype=int)
        cf[0] = 32768                                   # one flagged epoch per object
        off = (dra_r / 3600.0) / np.cos(np.radians(dec)) if b == 1 else 0.0
        out.append({"objectid": 626112000000000 + 1000 * fid + k, "filterid": fid, "ra": ra + off, "dec": dec,
                    "hmjd": curve["t"][m], "mag": mag, "magerr": merr, "catflags": cf})
    return out


def _write_shard(cache: Path, n_stars=10, dip_star=None):
    """Synthetic shard files (q1 g and r, q2 g only), checksum.md5 and the cached Gaia sample."""
    curves, _ = completeness.synthetic_shard(n_stars=n_stars, seed=11)
    sids = sorted(curves)
    objs, sample = [], []
    for k, sid in enumerate(sids):
        cur = curves[sid]
        if k == dip_star:
            t = cur["t"]
            i = int(np.argmax([np.sum((t >= x) & (t <= x + 5.0)) for x in t[: len(t) // 2]]))
            cur, _ = completeness.inject_box(cur, float(t[i]) - 0.01, 5.0, 0.12, 0.12)
        ra, dec = RA0 + 0.01 * k, DEC0
        objs += _objects_from_curve(cur, k, ra, dec)
        sample.append({"source_id": str(4000000000000000000 + k), "ra": repr(ra), "dec": repr(dec), "pmra": "",
                       "pmdec": "", "phot_g_mean_mag": "15.0", "bp_rp": "0.8", "ruwe": "1.0",
                       "phot_variable_best_class": "", "eb_source_id": ""})
    # a faint g-only object far from every Gaia star, and a short-lived object (fewer than N_BAND_MIN epochs)
    lone = dict(objs[0], objectid=626112000009999, ra=RA0 - 0.05)
    short = dict(objs[1], objectid=626112000008888, ra=RA0 - 0.06, hmjd=objs[1]["hmjd"][:10],
                 mag=objs[1]["mag"][:10], magerr=objs[1]["magerr"][:10], catflags=objs[1]["catflags"][:10])
    g = [o for o in objs if o["filterid"] == 1]
    r = [o for o in objs if o["filterid"] == 2]
    files = {"0/field000626/ztf_000626_zg_c12_q1_dr24.parquet": g[: n_stars // 2],
             "0/field000626/ztf_000626_zr_c12_q1_dr24.parquet": r[: n_stars // 2] + [short],
             "0/field000626/ztf_000626_zg_c12_q2_dr24.parquet": g[n_stars // 2:] + [lone],
             "0/field000626/ztf_000626_zr_c12_q2_dr24.parquet": r[n_stars // 2:]}
    lines = []
    for rel, rows in files.items():
        p = cache / "lc_dr24" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(_table(rows), p)
        lines.append(f"{hashlib.md5(p.read_bytes()).hexdigest()}  ./{rel}")
    lines.append("0123456789abcdef0123456789abcdef  ./0/field000626/ztf_000626_zi_c12_q1_dr24.parquet")
    lines.append("0123456789abcdef0123456789abcdef  ./1/field001670/ztf_001670_zg_c02_q1_dr24.parquet")
    (cache / "lc_dr24" / "checksum.md5").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with open(cache / f"{KEY}.sample.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=search.SAMPLE_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(sample)
    return sids, objs


def _objs(rows):
    return {"objectid": np.array([o[0] for o in rows], dtype=np.int64),
            "band": np.array([o[1] for o in rows], dtype=np.int64),
            "ra": np.array([o[2] for o in rows], dtype=float), "dec": np.array([o[3] for o in rows], dtype=float)}


def test_gr_pairing_by_position():
    a = 1 / 3600.0
    objs = _objs([(1, 0, 10.0, 20.0), (2, 1, 10.0 + 0.4 * a, 20.0),       # a pair, 0.38 arcsec apart
                  (3, 0, 10.0, 20.01), (4, 1, 10.0, 20.01 + 1.5 * a),     # 1.5 arcsec apart: not paired
                  (5, 0, 11.0, 20.0), (6, 1, 11.0, 20.0 + 0.2 * a), (7, 1, 11.0, 20.0 + 0.6 * a)])   # nearest wins
    src = ztfdata.pair_gr(objs)
    pairs = {(s["oid_g"], s["oid_r"]) for s in src}
    assert pairs == {(1, 2), (3, None), (None, 4), (5, 6), (None, 7)}
    assert ztfdata.GR_PAIR_ARCSEC == 1.0
    p = next(s for s in src if s["oid_g"] == 1)
    assert abs(p["ra"] - (10.0 + 0.2 * a)) < 1e-7
    sample = [{"source_id": "9", "query_ra": 10.0 + 0.2 * a, "query_dec": 20.0},
              {"source_id": "8", "query_ra": 10.0 + 0.9 * a, "query_dec": 20.0},     # also near, but further
              {"source_id": "7", "query_ra": 30.0, "query_dec": 0.0}]
    m = ztfdata.match_gaia(src, sample)
    assert list(m) == [9] and (m[9]["oid_g"], m[9]["oid_r"]) == (1, 2)


def test_exposure_ids():
    t = np.array([100.0, 100.0 + 10 / 86400, 100.0 + 60 / 86400, 101.0])
    e = ztfdata.exposure_ids({0: t, 1: np.array([100.0])})
    u, ids = e[0]
    assert list(ids) == [1, 1, 2, 3] and e[1][1][0] == 10_000_001


def test_keys_and_shard_list():
    inv = ztfdata.parse_checksums("aa  ./0/field000626/ztf_000626_zg_c12_q1_dr24.parquet\n"
                                  "bb  ./0/field000626/ztf_000626_zr_c12_q3_dr24.parquet\n"
                                  "cc  ./0/field000626/ztf_000626_zi_c12_q1_dr24.parquet\n"
                                  "dd  ./1/field001670/ztf_001670_zr_c02_q1_dr24.parquet\n"
                                  "ee  ./1/field001670/ztf_001670_zg_c02_q2_dr24.parquet\n")
    sizes = {"ztf_000626_zg_c12_q1_dr24.parquet": 15.0, "ztf_000626_zr_c12_q3_dr24.parquet": 30.0,
             "ztf_001670_zr_c02_q1_dr24.parquet": 900.0, "ztf_001670_zg_c02_q2_dr24.parquet": 200.0}
    assert ztfdata.bulk_shard_keys(inv, sizes) == ["ztf000626-c12", "ztf001670-c02-q1", "ztf001670-c02-q2"]
    assert ztfdata.shard_files("ztf000626-c12", inv) == [
        ("0/field000626/ztf_000626_zg_c12_q1_dr24.parquet", "aa"),
        ("0/field000626/ztf_000626_zr_c12_q3_dr24.parquet", "bb")]
    assert ztfdata.shard_files("ztf001670-c02-q2", inv) == [("1/field001670/ztf_001670_zg_c02_q2_dr24.parquet", "ee")]
    for bad in ("ztf000626-c12; rm -rf /", "ztf626-c12", "ztf000626-c17", "ztf000626-c12-q5"):
        with pytest.raises(ValueError):
            ztfdata.parse_bulk_key(bad)


def test_deduplicate():
    a = [{"source_id": 1, "n_g": 100, "n_r": 300, "z_dip": None}, {"source_id": 2, "n_g": 80, "n_r": 90}]
    b = [{"source_id": "1", "n_g": "200", "n_r": "250"}, {"source_id": "2", "n_g": "85", "n_r": "85"},
         {"source_id": "3", "n_g": "60", "n_r": "60"}]
    rows = search.deduplicate({"ztf001735-c09": b, "ztf000673-c14": a})
    assert [(int(r["source_id"]), r["shard"]) for r in rows] == [(1, "ztf001735-c09"), (2, "ztf000673-c14"),
                                                                    (3, "ztf001735-c09")]
    # equal epoch counts (170 and 170): the shard key that sorts first keeps the star
    assert rows[1]["n_g"] == 80


def test_bulk_shard_end_to_end(tmp_path):
    cache = tmp_path / "cache"
    sids, objs = _write_shard(cache, n_stars=10, dip_star=3)
    digests = []
    for out in ("a", "b"):
        assert search.main(["--shard", KEY, "--cache", str(cache), "--offline", "--out", str(tmp_path / out)]) == 0
        digests.append(canonical.digest(tmp_path / out / f"{KEY}.csv"))
    assert digests[0] == digests[1]
    ans = json.loads((tmp_path / "a" / f"{KEY}.answer.json").read_text(encoding="utf-8"))
    assert check_shard(ans) == [] and ans["n_candidates"] == 1
    c = ans["candidates"][0]
    assert c["id"] == str(4000000000000000003) and c["oid_g"] == 626112000001003 and c["oid_r"] == 626112000002003
    with open(tmp_path / "a" / f"{KEY}.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 10 and list(rows[0]) == search.OUT_COLUMNS
    assert all(r["oid_g"] and r["oid_r"] for r in rows)
    # n_input_rows counts every epoch of the matched objects (flagged ones included)
    assert ans["n_input_rows"] == sum(len(o["hmjd"]) for o in objs)
    # one flagged epoch per object is dropped
    curves, _ = search.load_curves(KEY, cache, offline=True)
    assert all(len(curves[k]["t"]) == sum(len(o["hmjd"]) for o in objs[2 * i: 2 * i + 2]) - 2
               for i, k in enumerate(sorted(curves)))
    # a corrupted cached file is refused
    p = cache / "lc_dr24" / "0/field000626/ztf_000626_zg_c12_q1_dr24.parquet"
    p.write_bytes(p.read_bytes()[:-10])
    with pytest.raises(RuntimeError):
        search.main(["--shard", KEY, "--cache", str(cache), "--offline", "--out", str(tmp_path / "c")])


def test_ranged_download_matches_md5(tmp_path, monkeypatch):
    """Large files are fetched as parallel range pieces (fake server, no network); the result passes the MD5
    check, and no more connections than the cap are open at once."""
    import threading
    import time as _time
    blob = np.random.default_rng(1).integers(0, 256, size=(5 << 20) + 12345, dtype=np.uint8).tobytes()
    rel = "0/field000001/ztf_000001_zg_c01_q1_dr24.parquet"
    md5 = hashlib.md5(blob).hexdigest()
    state = {"open": 0, "max": 0, "ranges": 0}
    lock = threading.Lock()

    class Resp:
        def __init__(self, data, status, headers):
            self.data, self.status, self.headers, self._pos = data, status, headers, 0

        def read(self, n=-1):
            if n is None or n < 0:
                n = len(self.data) - self._pos
            out = self.data[self._pos:self._pos + n]
            self._pos += len(out)
            return out

        def __enter__(self):
            with lock:
                state["open"] += 1
                state["max"] = max(state["max"], state["open"])
            return self

        def __exit__(self, *a):
            with lock:
                state["open"] -= 1

    def fake_urlopen(req, timeout=None):
        assert req.get_header("User-agent") == "SETICommons-kit"
        if req.get_method() == "HEAD":
            return Resp(b"", 200, {"Content-Length": str(len(blob)), "Accept-Ranges": "bytes"})
        rng = req.get_header("Range")
        if rng:
            a, b = (int(x) for x in rng.split("=")[1].split("-"))
            with lock:
                state["ranges"] += 1
            _time.sleep(0.01)
            return Resp(blob[a:b + 1], 206, {})
        return Resp(blob, 200, {})

    monkeypatch.setattr(ztfdata, "PIECE_MB", 1)
    monkeypatch.setattr(ztfdata.urllib.request, "urlopen", fake_urlopen)
    slots = threading.BoundedSemaphore(3)
    p = ztfdata.fetch_file(rel, md5, tmp_path, slots=slots)
    assert p.read_bytes() == blob
    assert state["ranges"] == 6 and state["max"] <= 3 + 1     # + the HEAD request, made before any piece


def test_light_curves_streamed_in_batches(tmp_path):
    """Reading light curves batch by batch (to bound memory) gives the same arrays whatever the batch size."""
    cache = tmp_path / "cache"
    _write_shard(cache, n_stars=10, dip_star=3)
    paths = sorted((cache / "lc_dr24").rglob("*.parquet"))
    objs = ztfdata.read_objects(paths, 1)
    wanted = objs["objectid"][::2]
    big = ztfdata.read_light_curves(paths, wanted, batch_rows=100000)
    small = ztfdata.read_light_curves(paths, wanted, batch_rows=3)
    assert sorted(big) == sorted(small) == sorted(int(x) for x in wanted)
    for o in big:
        for a, b in zip(big[o], small[o]):
            assert np.array_equal(a, b, equal_nan=True)
