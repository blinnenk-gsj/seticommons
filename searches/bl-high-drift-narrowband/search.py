"""Search for fast-drifting narrowband radio signals in Breakthrough Listen GBT 0002 data
(SETI Commons core search core-bl-0002-high-drift-narrowband).

One shard is one ON-OFF cadence (six 5-minute scans, ON target in scans 1, 3, 5) and one part of its band
(about 65,536 channels of 2.861 kHz = 187.5 MHz, a whole number of HDF5 chunk columns). For each scan the pipeline reads that part (plus one
4,096-channel margin on each side) of the mid-resolution `gpuspec.0002.h5` file with HTTP range requests,
divides each channel by its median over time, and sums the spectra along straight drift lines from 4 Hz/s up to
200 nHz x nu (about 380 Hz/s at the top of L band). Hits are local maxima of S/N >= HIT_SNR. A signal is an
event if a hit of the same drift, at the frequency its drift predicts, is present in all three ON scans with
combined S/N >= EVENT_SNR, and it is a candidate if nothing reaches OFF_SNR in any OFF scan at the extrapolated
frequency and drift, and it lies outside the listed satellite and radar bands. The exact test is in
preregistration.md; the constants here and there must agree.

Usage (from this folder):
    python search.py --shard c57457_48006.GJ699.p2                       # live: BL archive range reads
    python search.py --shard c57457_48006.GJ699.p2 --save-input cache    # also keep the downloaded bytes
    python search.py --shard c57457_48006.GJ699.p2 --input cache         # offline, from the saved bytes
Writes out/<shard>.csv (canonical: every hit of S/N >= REPORT_SNR and every event) and out/<shard>.answer.json.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import bldata   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("Breakthrough Listen open data archive, GBT gpuspec.0002.h5 files (bldata.berkeley.edu), "
                "file list and md5 from http://seti.berkeley.edu/opendata/api")
DRIFT_NU = 200e-9            # maximum |drift| = DRIFT_NU x frequency (Sheikh et al. 2019), per part at its top frequency
DRIFT_MIN_STEPS = 1          # |k| >= 1: total drift of at least one channel over the scan (about 9.8 Hz/s);
                             # k = 0 (|drift| < about 4.9 Hz/s) is the range of the earlier searches and is not searched
HIT_SNR = 5.0                # per-scan hit threshold (local maximum over drift and +-K_max channels)
EVENT_SNR = 10.0             # combined ON S/N (s1 + s2 + s3) / sqrt(3)
REPORT_SNR = 10.0            # hits written to the canonical file (all event members are written too)
OFF_SNR = 5.0                # an event is seen in an OFF scan if S/N >= OFF_SNR there
DRIFT_TOL_STEPS = 3          # drift match between scans, in drift steps (k units)
FREQ_TOL_CH = 3              # mid-scan frequency match: FREQ_TOL_CH channels + DRIFT_TOL_STEPS steps x elapsed time
MARGIN_CHUNKS = 1            # 4096-channel chunks read beyond the part on each side (drift extrapolation)
DC_BIN = bldata.NFINE // 2   # fine channel of the coarse-channel DC spike (set to zero after normalising)
# analysed frequency ranges (MHz) per band: receiver ranges without the notch filters
BAND_RANGES = {"L": [(1100.0, 1200.0), (1341.0, 1900.0)], "S": [(1800.0, 2300.0), (2360.0, 2800.0)]}
# satellite, aviation and radar allocations where high-drift transmitters are known: events here are counted as
# 'rfi_band' and are not candidates (MHz)
RFI_BANDS = [(1087.0, 1093.0, "ADS-B / Mode S"), (1164.0, 1215.0, "GNSS L5/E5"), (1525.0, 1559.0, "MSS downlink (Inmarsat)"),
             (1559.0, 1610.0, "GNSS L1/E1/B1, GLONASS L1"), (1610.0, 1626.5, "Iridium / Globalstar"),
             (1670.0, 1710.0, "meteorological satellites"), (2025.0, 2110.0, "space operation uplink"),
             (2200.0, 2290.0, "space research downlink"), (2400.0, 2500.0, "ISM 2.4 GHz / Globalstar downlink")]

HIT_COLUMNS = ["id", "kind", "scan", "role", "channel", "freq_mhz", "freq_mid_mhz", "drift_hz_s", "k", "snr"]
EVENT_COLUMNS = ["snr_on1", "snr_on2", "snr_on3", "snr_comb", "off_max1", "off_max2", "off_max3", "n_near",
                 "rfi_band", "cls"]
OUT_COLUMNS = HIT_COLUMNS + EVENT_COLUMNS


# ------------------------------------------------------------------ core: normalise and de-Doppler one scan

def normalise(power: np.ndarray, chan0: int) -> np.ndarray:
    """x = P / median_t(P) - 1 per channel (float32); DC-spike channels and dead channels set to 0."""
    p = np.asarray(power, dtype=np.float64)
    bp = np.median(p, axis=0)
    good = bp > 0
    x = np.zeros_like(p)
    x[:, good] = p[:, good] / bp[good] - 1.0
    dc = (np.arange(p.shape[1]) + chan0) % bldata.NFINE == DC_BIN
    x[:, dc] = 0.0
    return x.astype(np.float32)


def shifts(k: int, n: int) -> np.ndarray:
    """Channel offset of spectrum i (0..n-1) on the straight line that moves k channels over the scan; integer
    arithmetic, rounded half away from zero, so every platform gives the same lines."""
    i = np.arange(n, dtype=np.int64)
    s = (2 * abs(k) * i + (n - 1)) // (2 * (n - 1))
    return s if k >= 0 else -s


def dedoppler(x: np.ndarray, kmax: int) -> tuple[np.ndarray, np.ndarray]:
    """Drift sums S[j, c] = sum_i x[i, c + shift_k(i)] for k = ks[j] (|k| from DRIFT_MIN_STEPS to kmax, both signs).
    Lines that leave the array contribute zeros. Uses the time cumulative sum: one segment per channel step."""
    n, m = x.shape
    cs = np.zeros((n + 1, m), dtype=np.float64)
    np.cumsum(x, axis=0, dtype=np.float64, out=cs[1:])
    ks = np.array([k for k in range(-kmax, kmax + 1) if abs(k) >= DRIFT_MIN_STEPS], dtype=np.int64)
    out = np.zeros((len(ks), m), dtype=np.float64)
    for j, k in enumerate(ks):
        s = shifts(int(k), n)
        edges = np.r_[0, np.nonzero(np.diff(s))[0] + 1, n]
        acc = out[j]
        for a, b in zip(edges[:-1], edges[1:]):
            off = int(s[a])
            seg = cs[b] - cs[a]                     # sum over spectra a..b-1 of every channel
            if off >= 0:
                acc[:m - off] += seg[off:]
            else:
                acc[-off:] += seg[:m + off]
    return ks, out


def snr(S: np.ndarray, chan0: int) -> np.ndarray:
    """S/N of every drift sum: (S - median) / (1.4826 MAD), per drift and per coarse channel (1024 channels, aligned
    to the absolute channel number; a partial coarse channel at an array edge uses what it has)."""
    nk, m = S.shape
    out = np.zeros((nk, m), dtype=np.float32)
    start = 0
    while start < m:
        stop = min(m, start + bldata.NFINE - ((chan0 + start) % bldata.NFINE))
        blk = S[:, start:stop]
        med = np.median(blk, axis=1, keepdims=True)
        mad = 1.4826 * np.median(np.abs(blk - med), axis=1, keepdims=True)
        mad[mad <= 0] = np.inf
        out[:, start:stop] = (blk - med) / mad
        start = stop
    return out


def find_hits(R: np.ndarray, ks: np.ndarray, kmax: int, lo: int, hi: int) -> list[tuple[int, int, float]]:
    """(channel index in the array, k, S/N) of every local maximum with S/N >= HIT_SNR whose channel is in
    [lo, hi): the best drift of the channel, and the largest such value within +-kmax channels (ties: lowest
    channel)."""
    best = R.max(axis=0)
    arg = R.argmax(axis=0)
    m, w = len(best), kmax
    pad = np.full(m + 2 * w, -np.inf, dtype=np.float32)
    pad[w:w + m] = best
    win = np.lib.stride_tricks.sliding_window_view(pad, w)
    left = win[0:m].max(axis=1)                 # channels c-w .. c-1
    right = win[w + 1:w + 1 + m].max(axis=1)    # channels c+1 .. c+w
    keep = (best >= HIT_SNR) & (best > left) & (best >= right)
    keep[:lo] = False
    keep[hi:] = False
    return [(int(c), int(ks[arg[c]]), float(best[c])) for c in np.nonzero(keep)[0]]


class Scan:
    """One scan of the shard: its normalised de-Doppler S/N array and its hits."""

    def __init__(self, power: np.ndarray, hdr: dict, chan0: int, kmax: int, role: str, lo: int, hi: int):
        self.hdr, self.chan0, self.role = hdr, chan0, role
        self.n = power.shape[0]
        self.tspan = (self.n - 1) * float(hdr["tsamp"])
        self.foff_hz = float(hdr["foff"]) * 1e6
        self.step = self.foff_hz / self.tspan              # Hz/s per unit of k (negative: foff < 0)
        self.t0 = float(hdr["tstart"])                     # MJD of the first spectrum
        self.tmid = self.t0 + self.tspan / 2 / 86400.0     # MJD of the middle of the scan
        self.ks, S = dedoppler(normalise(power, chan0), kmax)
        self.R = snr(S, chan0)
        self.hits = find_hits(self.R, self.ks, kmax, lo, hi)

    def freq_mhz(self, c: int) -> float:
        return float(self.hdr["fch1"]) + (self.chan0 + c) * float(self.hdr["foff"])

    def mid_freq(self, c: int, k: int) -> float:
        """Frequency (MHz) of the drift line (c, k) at the middle of the scan: the best-measured point of a line
        (a line one step steeper and half a channel over fits almost as well)."""
        return self.freq_mhz(c) + self.drift(k) * self.tspan / 2e6

    def chan_of(self, f_mhz: float) -> float:
        return (f_mhz - float(self.hdr["fch1"])) / float(self.hdr["foff"]) - self.chan0

    def drift(self, k: int) -> float:
        return k * self.step


# ------------------------------------------------------------------ cadence logic

def in_ranges(f: float, ranges) -> bool:
    return any(a <= f < b for a, b in ranges)


def rfi_band(f: float) -> str:
    for a, b, name in RFI_BANDS:
        if a <= f < b:
            return name
    return ""


def _window(scan: Scan, fmid: float, tmid: float, drift: float) -> tuple[float, float]:
    """Predicted mid-scan frequency (MHz) in this scan of a signal at fmid (middle of the first ON scan, MJD tmid)
    with this drift, and the frequency tolerance (MHz)."""
    dt = (scan.tmid - tmid) * 86400.0
    fpred = fmid + drift * dt / 1e6
    tol = (FREQ_TOL_CH * abs(scan.foff_hz) + DRIFT_TOL_STEPS * abs(scan.step) * abs(dt)) / 1e6
    return fpred, tol


def best_near(scan: Scan, fmid: float, tmid: float, drift: float) -> float:
    """Largest S/N of the scan's de-Doppler array within the frequency and drift tolerance of the signal."""
    fpred, tol = _window(scan, fmid, tmid, drift)
    tol_ch = tol / abs(float(scan.hdr["foff"]))
    best = 0.0
    for j in np.nonzero(np.abs(scan.ks * scan.step - drift) <= DRIFT_TOL_STEPS * abs(scan.step) + 1e-9)[0]:
        c = scan.chan_of(fpred - scan.drift(int(scan.ks[j])) * scan.tspan / 2e6)
        a, b = max(0, int(math.floor(c - tol_ch))), min(scan.R.shape[1], int(math.ceil(c + tol_ch)) + 1)
        if a < b:
            best = max(best, float(scan.R[j, a:b].max()))
    return best


def match_hit(scan: Scan, fmid: float, tmid: float, drift: float):
    """The strongest hit of the scan consistent with the signal (mid-scan frequency and drift tolerance), or None."""
    fpred, tol = _window(scan, fmid, tmid, drift)
    best = None
    for h in scan.hits:
        if (abs(scan.mid_freq(h[0], h[1]) - fpred) <= tol
                and abs(scan.drift(h[1]) - drift) <= DRIFT_TOL_STEPS * abs(scan.step) + 1e-9):
            if best is None or h[2] > best[2]:
                best = h
    return best


def analyse(scans: list[Scan], lo: int, hi: int, band: str) -> list[dict]:
    """Rows of the canonical output: hits (S/N >= REPORT_SNR or event members) and events."""
    on = [scans[0], scans[2], scans[4]]
    off = [scans[1], scans[3], scans[5]]
    rows, members = [], set()
    events = []
    for h1 in on[0].hits:
        c1, k1, s1 = h1
        f1, d1 = on[0].freq_mhz(c1), on[0].drift(k1)
        if not in_ranges(f1, BAND_RANGES[band]):
            continue
        fm, tm = on[0].mid_freq(c1, k1), on[0].tmid
        h2 = match_hit(on[1], fm, tm, d1)
        if h2 is None:
            continue
        h3 = match_hit(on[2], fm, tm, d1)
        if h3 is None:
            continue
        comb = (s1 + h2[2] + h3[2]) / math.sqrt(3.0)
        if comb < EVENT_SNR:
            continue
        offs = [best_near(o, fm, tm, d1) for o in off]
        rb = rfi_band(f1)
        n_near = sum(1 for h in on[0].hits if abs(h[0] - c1) * abs(on[0].foff_hz) <= 1e6)
        cls = "off" if max(offs) >= OFF_SNR else "rfi_band" if rb else "candidate"
        events.append({"id": f"e{on[0].chan0 + c1:07d}", "kind": "event", "scan": 1, "role": "ON",
                       "channel": on[0].chan0 + c1, "freq_mhz": f1, "freq_mid_mhz": fm, "drift_hz_s": d1, "k": k1, "snr": comb,
                       "snr_on1": s1, "snr_on2": h2[2], "snr_on3": h3[2], "snr_comb": comb,
                       "off_max1": offs[0], "off_max2": offs[1], "off_max3": offs[2], "n_near": n_near,
                       "rfi_band": rb, "cls": cls})
        members |= {(0, c1), (2, h2[0]), (4, h3[0])}
    for si, sc in enumerate(scans):
        for c, k, s in sc.hits:
            f = sc.freq_mhz(c)
            if (s >= REPORT_SNR and in_ranges(f, BAND_RANGES[band])) or (si, c) in members:
                rows.append({"id": f"h{si + 1}_{sc.chan0 + c:07d}", "kind": "hit", "scan": si + 1, "role": sc.role,
                             "channel": sc.chan0 + c, "freq_mhz": f, "freq_mid_mhz": sc.mid_freq(c, k),
                             "drift_hz_s": sc.drift(k), "k": k, "snr": s})
    return rows + events


PART_CHANS = 65536           # target part width: about 187.5 MHz, one BL compute node


def cols_per_part(width: int) -> int:
    """Chunk columns per part: 16 for 4096-channel chunks (65,536 channels), 13 for 4928, 11 for 5488, 1 for 65536."""
    return max(1, PART_CHANS // int(width))


def part_window(part: int, nchans: int, width: int) -> tuple[int, int, int, int]:
    """(read start, read stop, owned start, owned stop) channel numbers of a part: cols_per_part(width) chunk
    columns of `width` channels, read with MARGIN_CHUNKS more columns on each side."""
    per = cols_per_part(width) * width
    c0, c1 = part * per, min(nchans, (part + 1) * per)
    if c0 >= nchans:
        raise ValueError(f"part {part} is beyond the file's {nchans} channels")
    m = MARGIN_CHUNKS * width
    return max(0, c0 - m), min(nchans, c1 + m), c0, c1


def n_parts(nchans: int, width: int) -> int:
    return -(-nchans // (cols_per_part(width) * width))


def part_overlaps_band(part: int, layout: dict, band: str) -> bool:
    """Does the part's frequency range overlap the analysed ranges of the band?"""
    _, _, c0, c1 = part_window(part, int(layout["nchans"]), int(layout["chunk"]))
    fa = float(layout["fch1"]) + c0 * float(layout["foff"])
    fb = float(layout["fch1"]) + c1 * float(layout["foff"])
    lo, hi = min(fa, fb), max(fa, fb)
    return any(a < hi and lo < b for a, b in BAND_RANGES[band])


def kmax_for(hdr: dict, c0: int, c1: int, n: int) -> int:
    f_top = max(float(hdr["fch1"]) + c0 * float(hdr["foff"]), float(hdr["fch1"]) + c1 * float(hdr["foff"]))
    tspan = (n - 1) * float(hdr["tsamp"])
    return int(math.ceil(DRIFT_NU * f_top * 1e6 * tspan / abs(float(hdr["foff"]) * 1e6)))


def search_arrays(powers: list[np.ndarray], hdrs: list[dict], r0: int, c0: int, c1: int, band: str):
    """Search one shard given the six (n_spectra, channels) arrays read from channel r0. Returns (rows, kmax)."""
    kmax = kmax_for(hdrs[0], c0, c1, powers[0].shape[0])
    scans = [Scan(p, h, r0, kmax, "ON" if i % 2 == 0 else "OFF", c0 - r0, c1 - r0)
             for i, (p, h) in enumerate(zip(powers, hdrs))]
    return analyse(scans, c0 - r0, c1 - r0, band), kmax, scans


# ------------------------------------------------------------------ shard I/O

def load_cadence(cid: str) -> dict:
    table = json.loads((HERE / "cadences.json").read_text(encoding="utf-8"))
    if cid not in table:
        raise KeyError(f"cadence {cid} is not in cadences.json")
    return table[cid]


def read_shard(key: str, input_dir: str | None, save_dir: str | None, threads: int):
    cid, part = bldata.parse_key(key)
    cad = load_cadence(cid)
    powers, hdrs, info = [], [], {"bytes": 0, "requests": 0}
    win = None

    def window(hdr):
        nonlocal win
        w = part_window(part, int(hdr["nchans"]), int(hdr["chunks"][-1]))
        if win is not None and w != win:
            raise RuntimeError(f"scans of the cadence have different channel layouts: {w} vs {win}")
        win = w
        return w[0], w[1]

    for j, f in enumerate(cad["files"]):
        if input_dir:
            rf = bldata.RangeFile(pack=Path(input_dir) / f"{key}.scan{j + 1}.rpk")
            if rf.url != f["url"]:
                raise RuntimeError(f"saved input {j + 1} is for {rf.url}, not {f['url']}")
        else:
            rf = bldata.RangeFile(f["url"], f.get("size"))
        arr, hdr, _ = bldata.read_subband(rf, threads=threads, part_of=window)
        powers.append(arr)
        hdrs.append(hdr)
        info["bytes"] += rf.bytes_fetched
        info["requests"] += rf.requests
        if save_dir:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            rf.save_pack(Path(save_dir) / f"{key}.scan{j + 1}.rpk")
    return cad, part, powers, hdrs, win, info


def check_cadence(hdrs: list[dict]) -> None:
    h0 = hdrs[0]
    for h in hdrs[1:]:
        for k in ("fch1", "foff", "nchans"):
            if abs(float(h[k]) - float(h0[k])) > 1e-9:
                raise RuntimeError(f"scans of the cadence differ in {k}: {h[k]} vs {h0[k]}")
    t = [float(h["tstart"]) for h in hdrs]
    if any(b <= a for a, b in zip(t, t[1:])):
        raise RuntimeError("scans are not in time order")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.scanN.rpk range packs saved by --save-input")
    ap.add_argument("--save-input", help="also save the downloaded byte ranges to this folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=6, help="parallel HTTP range requests")
    a = ap.parse_args(argv)
    t0, c0cpu = time.time(), time.process_time()
    cad, part, powers, hdrs, win, info = read_shard(a.shard, a.input, a.save_input, a.threads)
    t_read = time.time() - t0
    check_cadence(hdrs)
    n = min(p.shape[0] for p in powers)
    rows, kmax, scans = search_arrays(powers, hdrs, win[0], win[2], win[3], cad["band"])
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="id")
    cands = sorted((r for r in rows if r["kind"] == "event" and r["cls"] == "candidate"),
                   key=lambda r: (-r["snr_comb"], r["id"]))
    on = cad["files"][0]
    cands = [canonical.candidate(
        f"{cad['cadence']}:{r['id']}", r["snr_comb"], on.get("ra") or cad.get("ra"), on.get("dec") or cad.get("dec"),
        None, f"bl_target:{cad['target']}", freq_mhz=r["freq_mhz"], drift_hz_s=r["drift_hz_s"],
        snr_on=[r["snr_on1"], r["snr_on2"], r["snr_on3"]], off_max=[r["off_max1"], r["off_max2"], r["off_max3"]],
        mjd=cad["mjd"], band=cad["band"], files=[f["url"] for f in cad["files"]]) for r in cands]
    release = DATA_RELEASE + (f" (local range packs {Path(a.input).name}/{a.shard}.*)" if a.input else "")
    n_input = int(sum(p.size for p in powers))
    ans = canonical.shard_answer(path, n_input, cands, release, runtime_s=time.time() - t0,
                                 packages=("numpy", "h5py", "hdf5plugin"))
    ev = [r for r in rows if r["kind"] == "event"]
    ans["summary"] = {"n_hits": int(sum(len(s.hits) for s in scans)),
                      "n_hits_report": int(sum(r["kind"] == "hit" for r in rows)), "n_events": len(ev),
                      "n_off": sum(r["cls"] == "off" for r in ev), "n_rfi_band": sum(r["cls"] == "rfi_band" for r in ev),
                      "n_candidate": sum(r["cls"] == "candidate" for r in ev), "kmax": kmax}
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {cad['target']} {cad['band']} part {part}, channels {win[2]}-{win[3]} "
          f"(read {win[0]}-{win[1]}), {n} spectra, kmax {kmax} "
          f"(|drift| {abs(scans[0].step) * DRIFT_MIN_STEPS:.1f}-{abs(scans[0].step) * kmax:.0f} Hz/s), "
          f"{json.dumps(ans['summary'])}, digest {ans['digest']}")
    print(f"timing: read {t_read:.1f} s, total {time.time() - t0:.1f} s wall, {time.process_time() - c0cpu:.1f} s CPU; "
          f"downloaded {info['bytes'] / 1e6:.1f} MB in {info['requests']} requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
