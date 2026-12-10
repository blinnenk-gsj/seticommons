"""Offline tests of the BL negative-DM pulse search. Fixtures (tests/fixtures, under 1 MB) are real BL bytes:

* head64k.bin: the first 64 kB of the test-shard file (HDF5 superblock, attributes, B-tree root)
* chunk0_part.bin: chunk 0 of that file cut to its first 16 bitshuffle/LZ4 blocks (header total rewritten)
* chunk0_part.json: sha256 and first values of the decoded part (checked against h5py + hdf5plugin when made)
* excerpt.npz: 2048 summed samples x 128 channels (1126.8-1173.3 MHz) of the decoded test shard
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import bldata   # noqa: E402
import completeness   # noqa: E402
import dedisperse as D   # noqa: E402
import search   # noqa: E402

FIX = HERE / "fixtures"
TEST_FILE_SIZE = 1286833424


def test_hdf5_header_and_btree_root():
    head = (FIX / "head64k.bin").read_bytes()
    hdr = bldata.h5_header(head, TEST_FILE_SIZE)
    assert hdr["shape"] == [838479, 1, 2048]
    assert hdr["chunks"] == [2048, 1, 512]
    assert list(hdr["filters"]) == ["32008"]
    assert hdr["attrs"]["source_name"] == "GJ699"
    assert abs(hdr["attrs"]["tsamp"] - 0.000349525333) < 1e-12
    root, ndim = bldata.btree_root(head, hdr["ohdr"])
    assert (root, ndim) == (7616, 4)
    node = bldata.parse_btree_node(head[root:root + bldata.node_bytes(ndim)], ndim)
    assert node["level"] == 1 and len(node["entries"]) == 29
    assert node["entries"][0]["offset"] == (0, 0, 0) and node["entries"][0]["child"] == 51190332


def test_decode_real_chunk():
    raw = (FIX / "chunk0_part.bin").read_bytes()
    ref = json.loads((FIX / "chunk0_part.json").read_text())
    a = bldata.decode_bitshuffle_lz4(raw)
    assert a.size == ref["n"]
    assert hashlib.sha256(a.tobytes()).hexdigest() == ref["sha256"]
    assert a.reshape(-1, 512)[0, :8].tolist() == ref["row0"]


def test_bitunshuffle_inverts_bitshuffle():
    rng = np.random.default_rng(0)
    x = rng.integers(0, 256, 8192, dtype=np.uint8)
    bits = np.unpackbits(x[:, None], axis=1, bitorder="little")          # (n, 8): bit j of element e
    planes = np.packbits(bits.T, axis=1, bitorder="little").reshape(-1)  # bitshuffle: 8 planes of n/8 bytes
    assert np.array_equal(bldata.bitunshuffle(planes, x.size), x)


def test_fdmt_finds_dispersed_pulse():
    nch, nt, dt = 256, 4000, 0.0014
    bd = D.band(1126.8, 1126.8 + 0.366 * 8 * (nch - 1), nch)
    maxd = D.max_delay(bd, 1000, dt)
    img = np.zeros((nch, nt), np.float32)
    dm, tc = 400.0, 2000
    delays = np.rint(D.K_DM * dm * (1 / bd["freqs"] ** 2 - 1 / bd["f_c"] ** 2) / dt).astype(int)
    img[np.arange(nch), tc + delays] = 1
    y = D.fdmt(img, bd["f_min"], bd["f_max"], maxd)
    d, t = np.unravel_index(np.argmax(y), y.shape)
    assert abs(d - dm * bd["k_band"] / dt) <= 2
    assert abs(t - round(d * bd["frac_c"]) - tc) <= 2


def _excerpt():
    z = np.load(FIX / "excerpt.npz")
    X, f_lo, foff = z["X"], float(z["f_lo"]), float(z["foff"])
    n, nch = X.shape
    meta = {"attrs": {"fch1": f_lo, "foff": foff, "tsamp": float(z["tsamp"]), "tstart": 57457.555625},
            "shape": [n * search.DS, 1, nch],
            "segment": {"n_seg": 1, "k": 0, "own0": 0, "own1": n * search.DS, "load0": 0, "load1": n * search.DS}}
    return X, meta


SCAN = {"dist_pc": "1.83", "band": "L"}


def test_real_excerpt_injection_recovered_with_sign():
    X, meta = _excerpt()
    seg = {"meta": meta, "blob": b""}
    bd = search.band_of_meta(meta)
    dt = meta["attrs"]["tsamp"] * search.DS
    sub = X.astype(np.float32)
    med = np.median(sub, axis=0)
    sig = 1.4826 * np.median(np.abs(sub - med), axis=0)
    pulses = [{"dm": -400.0, "w": 4, "snr": 40.0, "t": 700}, {"dm": 400.0, "w": 4, "snr": 40.0, "t": 1400}]
    Y = completeness.inject(X, sig, bd, dt, pulses)
    rows, _ = search.process(seg, SCAN, X=Y)
    got = {r["cls"]: r for r in rows if r["candidate"]}
    assert set(got) == {"negative", "excess"}
    assert abs(got["negative"]["t_idx"] - 700) <= 6 and got["negative"]["dm"] < -200
    assert abs(got["excess"]["t_idx"] - 1400) <= 6 and got["excess"]["dm"] > 200
    rows2, _ = search.process(seg, SCAN, X=Y)
    assert rows == rows2


def test_real_excerpt_without_injection_has_no_candidate():
    X, meta = _excerpt()
    rows, info = search.process({"meta": meta, "blob": b""}, SCAN, X=X)
    assert not any(r["candidate"] for r in rows)
    assert info["n_spectra"] == X.shape[0] * search.DS


def test_end_to_end_offline_digest_is_stable(tmp_path):
    """search.py --input on a synthetic filterbank segment: same digest twice, canonical header."""
    X, meta = _excerpt()
    n, nch = X.shape
    raw = np.clip(X // 4, 0, 255).astype(np.uint8)[:, ::-1]       # stored highest frequency first, as BL does
    raw = np.repeat(raw, search.DS, axis=0)
    key = "bl57457_48006_0003-0"
    fil_meta = {"url": "https://example.invalid/x.0001.fil", "file_size": raw.size, "format": "fil",
                "shape": [raw.shape[0], 1, nch], "chunks": [2048, 1, nch],
                "attrs": {"fch1": meta["attrs"]["fch1"] + meta["attrs"]["foff"] * (nch - 1),
                          "foff": -meta["attrs"]["foff"], "tsamp": meta["attrs"]["tsamp"], "tstart": 57457.555625,
                          "nbits": 8, "nchans": nch},
                "segment": {"n_seg": 4, "k": 0, "own0": 0, "own1": raw.shape[0], "load0": 0, "load1": raw.shape[0]},
                "range": [0, raw.size], "chunk_list": [], "index_s": 0, "fetch_s": 0}
    cache = tmp_path / "cache"
    bldata.save_segment(cache, key, {"meta": fil_meta, "blob": raw.tobytes()})
    scans = tmp_path / "scans.csv"
    scans.write_text("scan,target,band,mjd,ra,dec,dist_pc,sptype,size,n_seg,md5,url\n57457_48006_0003,GJ699,L,57457.5,"
                     "269.44833,4.73917,1.83,M3.5V,1,4,0,https://example.invalid/x.0001.fil\n", encoding="utf-8")
    digests = []
    for i in range(2):
        out = tmp_path / f"out{i}"
        assert search.main(["--shard", key, "--input", str(cache), "--out", str(out), "--scans", str(scans)]) == 0
        ans = json.loads((out / f"{key}.answer.json").read_text())
        digests.append(ans["digest"])
        assert (out / f"{key}.csv").read_text().splitlines()[0] == ",".join(search.OUT_COLUMNS)
    assert digests[0] == digests[1]


@pytest.mark.parametrize("key", ["bl57457_48006_0003-123", "x57457_48006_0003-0", "bl57457_48006-0"])
def test_bad_keys_rejected(key):
    with pytest.raises(ValueError):
        search.parse_key(key)
