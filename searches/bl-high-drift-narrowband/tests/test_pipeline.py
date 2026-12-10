"""Offline tests for the high-drift narrowband pipeline. Run from the search folder:  python -m pytest tests -q

The fixture (tests/fixtures/gj699_L_fixture.npz, made by tests/make_fixture.py from the saved input of the test
shard) holds real Breakthrough Listen data: 512 channels x all spectra of the six scans of the GJ699 L-band
cadence of MJD 57457, quantised to 8 bits relative to each channel's median over time (quantisation step 0.15%,
about a tenth of the noise per sample). Breakthrough Listen data are public; see README for credit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import search   # noqa: E402
import bldata   # noqa: E402
import completeness   # noqa: E402
from opensetikit import canonical   # noqa: E402

FIX = HERE / "fixtures" / "gj699_L_fixture.npz"
FIXTURE_DIGEST = "00b8452d6109378de25ded8d087ce10fc105536308145484a0975c562cd0be63"   # no hits >= 10 in this quiet block


def load_fixture():
    z = np.load(FIX, allow_pickle=False)
    hdrs = json.loads(str(z["hdrs"]))
    q, bp, step = z["q"], z["bp"], float(z["qstep"])
    powers = [(bp[j] * (1.0 + (q[j].astype(np.float64) - 128.0) * step)).astype(np.float32) for j in range(6)]
    return powers, hdrs, int(z["r0"]), str(z["band"])


@pytest.fixture(scope="module")
def fx():
    return load_fixture()


def run(powers, hdrs, r0, band, margin=40):
    m = powers[0].shape[1]
    rows, kmax, scans = search.search_arrays(powers, hdrs, r0, r0 + margin, r0 + m - margin, band)
    return rows, kmax, scans


def test_shifts():
    for n in (273, 277, 279):
        for k in (1, 7, 39):
            s = search.shifts(k, n)
            assert s[0] == 0 and s[-1] == k and np.all(np.diff(s) >= 0)
            assert np.array_equal(search.shifts(-k, n), -s)


def test_dedoppler_matches_brute_force():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(50, 200)).astype(np.float32)
    ks, S = search.dedoppler(x, 6)
    for j, k in enumerate(ks):
        s = search.shifts(int(k), 50)
        ref = np.zeros(200)
        for c in range(200):
            idx = c + s
            ok = (idx >= 0) & (idx < 200)
            ref[c] = x[np.nonzero(ok)[0], idx[ok]].astype(np.float64).sum()
        assert np.allclose(S[j], ref, atol=1e-4)


def test_fixture_is_quiet_and_digest_stable(fx, tmp_path):
    powers, hdrs, r0, band = fx
    rows1, kmax, scans = run(powers, hdrs, r0, band)
    rows2, _, _ = run(powers, hdrs, r0, band)
    d1 = canonical.write_canonical(tmp_path / "a.csv", rows1, search.OUT_COLUMNS)
    d2 = canonical.write_canonical(tmp_path / "b.csv", rows2, search.OUT_COLUMNS)
    assert d1 == d2
    if FIXTURE_DIGEST != "PLACEHOLDER":
        assert d1 == FIXTURE_DIGEST
    assert not any(r["kind"] == "event" and r["cls"] == "candidate" for r in rows1)
    # the S/N of the de-Doppler sums of real noise is close to unit scatter
    R = scans[0].R[:, 40:-40]
    assert 0.8 < 1.4826 * np.median(np.abs(R - np.median(R))) < 1.2


def _inject(powers, hdrs, r0, f0, drift, snr, scans_idx):
    out = list(powers)
    for i in scans_idx:
        dt0 = (float(hdrs[i]["tstart"]) - float(hdrs[0]["tstart"])) * 86400.0
        amp = snr * completeness.sigma_x(powers[i]) / np.sqrt(powers[i].shape[0])
        out[i] = completeness.inject(powers[i], hdrs[i], r0, np.array([f0]), drift, dt0, amp)
    return out


@pytest.mark.parametrize("drift", [-60.0, 25.0])
def test_injected_tone_in_on_scans_is_candidate(fx, drift):
    powers, hdrs, r0, band = fx
    f0 = float(hdrs[0]["fch1"]) + (r0 + 256.3) * float(hdrs[0]["foff"])
    rows, kmax, scans = run(_inject(powers, hdrs, r0, f0, drift, 15.0, (0, 2, 4)), hdrs, r0, band)
    ev = [r for r in rows if r["kind"] == "event" and r["cls"] == "candidate"]
    assert len(ev) == 1
    fmid = f0 + drift * scans[0].tspan / 2e6
    assert abs(ev[0]["freq_mid_mhz"] - fmid) <= search.FREQ_TOL_CH * abs(float(hdrs[0]["foff"]))
    assert abs(ev[0]["drift_hz_s"] - drift) <= search.DRIFT_TOL_STEPS * abs(scans[0].step)
    assert ev[0]["snr_comb"] >= search.EVENT_SNR


def test_tone_in_off_scans_is_vetoed(fx):
    powers, hdrs, r0, band = fx
    f0 = float(hdrs[0]["fch1"]) + (r0 + 256.3) * float(hdrs[0]["foff"])
    rows, _, _ = run(_inject(powers, hdrs, r0, f0, -60.0, 15.0, range(6)), hdrs, r0, band)
    ev = [r for r in rows if r["kind"] == "event"]
    assert ev and all(r["cls"] == "off" for r in ev)


def test_weak_tone_is_not_an_event(fx):
    powers, hdrs, r0, band = fx
    f0 = float(hdrs[0]["fch1"]) + (r0 + 256.3) * float(hdrs[0]["foff"])
    rows, _, _ = run(_inject(powers, hdrs, r0, f0, -60.0, 2.0, (0, 2, 4)), hdrs, r0, band)
    assert not [r for r in rows if r["kind"] == "event"]


def test_rangefile_reads_only_needed_chunks_and_pack_roundtrip(tmp_path, monkeypatch):
    import h5py
    import hdf5plugin
    rng = np.random.default_rng(3)
    data = rng.random((20, 1, 4 * 4096), dtype=np.float32)
    path = tmp_path / "t.h5"
    with h5py.File(path, "w") as f:
        d = f.create_dataset("data", data=data, chunks=(5, 1, 4096), **hdf5plugin.Bitshuffle())
        d.attrs.update({"fch1": 1500.0, "foff": -0.00286102294921875, "nchans": 4 * 4096, "tsamp": 1.07,
                        "tstart": 57000.0, "source_name": "T"})
    blob = path.read_bytes()
    calls = []

    def fake_fetch(self, a, b):
        calls.append((a, b))
        self.bytes_fetched += b - a
        self.requests += 1
        return blob[a:b]

    monkeypatch.setattr(bldata.RangeFile, "fetch", fake_fetch)
    rf = bldata.RangeFile("https://example.invalid/t.h5", len(blob))
    arr, hdr, win = bldata.read_subband(rf, 4096, 8192)
    assert np.array_equal(arr, data[:, 0, 4096:8192])
    assert hdr["nchans"] == 16384 and hdr["chunks"] == [5, 1, 4096]
    assert rf.bytes_fetched < 0.75 * len(blob) or len(blob) < 200_000
    rf.save_pack(tmp_path / "t.rpk")
    monkeypatch.setattr(bldata.RangeFile, "fetch", lambda *a: (_ for _ in ()).throw(AssertionError("network")))
    off = bldata.RangeFile(pack=tmp_path / "t.rpk")
    arr2, _, _ = bldata.read_subband(off, 4096, 8192)
    assert np.array_equal(arr, arr2)


def _row(target, mjd, scan, url_session="AGBT16A_999_81", cf=1501.46484375):
    name = f"spliced_blc02030405_2bit_guppi_{int(mjd)}_{scan * 300:05d}_{target}_{scan:04d}.gpuspec.0002.h5"
    return {"url": f"https://bldata.berkeley.edu/pipeline/{url_session}/holding/{name}", "md5sum": "0" * 32,
            "size": 1, "target": target, "mjd": mjd, "telescope": "GBT", "file_type": "HDF5", "center_freq": cf,
            "ra": 1.0, "decl": 2.0}


def test_cadence_grouping_and_keys():
    t = 57457.5
    abacad = [_row(n, t + i * 5.5 / 1440, i + 3) for i, n in
              enumerate(["HIP1", "HIP2", "HIP1", "HIP3", "HIP1", "HIP4"])]
    broken = [_row(n, t + 1 + i * 5.5 / 1440, i + 20) for i, n in
              enumerate(["HIP5", "HIP5", "HIP5", "HIP6", "HIP5", "HIP7"])]
    cads = bldata.cadences_from_rows(abacad + broken)
    assert len(cads) == 1 and cads[0]["target"] == "HIP1" and cads[0]["band"] == "L"
    key = bldata.shard_key(cads[0], 2)
    assert bldata.parse_key(key) == (cads[0]["cadence"], 2)
    assert len(key) <= 40
    assert bldata.safe_name("a b;rm -rf /") == "a-b-rm--rf--"
    with pytest.raises(KeyError):
        bldata.parse_key("c1; rm -rf /")


def test_part_windows():
    assert search.part_window(1, 262144, 4096) == (61440, 135168, 65536, 131072)
    assert search.part_window(0, 262144, 4096)[0] == 0
    assert search.n_parts(262144, 4096) == 4 and search.n_parts(315392, 4928) == 5
    assert search.cols_per_part(65536) == 1 and search.cols_per_part(5488) == 11
