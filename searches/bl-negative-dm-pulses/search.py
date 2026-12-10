"""Radio pulses that sweep the wrong way: negative and excess dispersion in Breakthrough Listen GBT data.

One shard is one time segment (a quarter, about 73 s) of one ON scan of a nearby star in the BL GBT 0001 product
(366 kHz x 349.5 us) at L band (1.1-1.9 GHz) or S band (1.8-2.7 GHz). Shard key: bl<scan id>-<segment>, e.g.
bl57457_48006_0003-0; the scan id names the file in scans.csv (built by catalog.py from the BL open-data API).

The pipeline reads the segment with HTTP range requests (bldata.py), sums 4 samples (1.398 ms), normalises each
channel, removes the undispersed (zero-DM) signal, and dedisperses over DM -1000..+1000 pc cm^-3 with FDMT
(dedisperse.py; negative DMs by time reversal). Boxcars of 1-64 samples (1.4-89 ms) give an S/N for every DM,
width and arrival time; events above SNR_REPORT are clustered in time. Each cluster gets a class from its best DM:

  negative   DM < -max(1, 3 sigma_DM): the low frequencies arrive first; no plasma does this
  excess     DM > DM_max(star) + 3 sigma_DM: more dispersion than the line of sight to the star allows
  plasma     anything else (consistent with the star's own line of sight, or the sweep is not resolved)

and negative/excess clusters with S/N >= SNR_CUT get three re-measurements by brute-force dedispersion: the S/N
again (consistency), at the mirror DM (sweep direction), and in four sub-bands (broadband). A cluster that passes
all three is a candidate and goes to one independent vetter. The exact rules are in preregistration.md; the
constants here and there must agree.

Usage (from this folder):
    python search.py --shard bl57457_48006_0003-0                     # live: range reads from bldata.berkeley.edu
    python search.py --shard bl57457_48006_0003-0 --save-input cache  # also keep the fetched bytes (about 330 MB)
    python search.py --shard bl57457_48006_0003-0 --input cache       # offline, from the saved bytes
Writes out/<shard>.csv (canonical output, one row per pulse cluster) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import bldata   # noqa: E402
import catalog   # noqa: E402
import dedisperse as D   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = "Breakthrough Listen open data, GBT 0001 product (bldata.berkeley.edu; API seti.berkeley.edu/opendata)"
DS = 4                        # native samples summed: 4 x 349.5 us = 1.398 ms
DM_LIMIT = 1000.0             # |DM| searched, pc cm^-3
WIDTHS = (1, 2, 4, 8, 16, 32, 64)   # boxcar widths in downsampled samples (1.4 to 89 ms)
N_KEEP = 2048                 # channels searched: the 2048 (750 MHz) nearest the band centre, or all if fewer
F_CENTRE = {"L": 1500.0, "S": 2300.0}   # MHz
BLOCK = 8192                  # output samples per FDMT block
CLIP = 6.0                    # normalised values clipped to +-CLIP
IMPULSIVE_FRAC = 0.01         # a channel is masked in a block if more than 1% of its samples are > 5 sigma
NEG_SIGMA = 3                 # negative class: DM < -max(1, 3 sigma_DM), i.e. delay rows d > 3 w
SNR_REPORT = 7.0              # clusters written to the canonical file
SNR_CUT = 8.0                 # negative/excess clusters tested further (calibrated: preregistration.md)
SNR_CHECK_MIN = 6.5           # brute-force S/N needed to confirm the FDMT detection
DIRECTION_MIN = 3.0           # S/N(DM) - S/N(-DM) needed to call the sweep direction
SUB_MIN, SUB_N, SUB_FRAC = 2.0, 3, 0.7   # >= 3 of 4 sub-bands at S/N >= 2; no sub-band > 70% of the S/N^2
NE_MAX = 0.1                  # cm^-3: generous upper bound on the mean electron density within 200 pc
DIST_UNKNOWN = 100.0          # pc, used when the target table gives no distance
STORM = 20                    # more candidates than this in one shard: an RFI storm (only the top one is sent)
CHECK_HALF = 1000             # half-length (samples) of the brute-force re-measurement window
SEED_KEY = re.compile(r"^bl(\d{5}_\d{5}_\d{4})-(\d{1,2})$")

OUT_COLUMNS = ["t_idx", "t_s", "mjd_c", "dm", "sigma_dm", "width_ms", "snr", "n_events", "dm_lo", "dm_hi", "cls",
               "snr_check", "snr_mirror", "sub1", "sub2", "sub3", "sub4", "broadband", "direction", "snr_nofilt",
               "snr_zero", "swept", "candidate", "storm"]


def parse_key(key: str) -> tuple[str, int]:
    m = SEED_KEY.match(key)
    if not m:
        raise ValueError(f"shard key {key!r} is not bl<mjd>_<sec>_<scan>-<segment>")
    return m.group(1), int(m.group(2))


def scan_row(key: str, scans: dict | None = None) -> tuple[dict, int]:
    sid, k = parse_key(key)
    scans = scans if scans is not None else catalog.read_scans()
    if sid not in scans:
        raise KeyError(f"scan {sid} is not in scans.csv or psr_scans.csv")
    if k >= int(scans[sid]["n_seg"]):
        raise ValueError(f"scan {sid} has {scans[sid]['n_seg']} segments; {key} does not exist")
    return scans[sid], k


def dm_max_star(scan: dict) -> float:
    d = float(scan["dist_pc"]) if scan.get("dist_pc") not in (None, "") else DIST_UNKNOWN
    return max(1.0, NE_MAX * 2.0 * d)


# ------------------------------------------------------------------ detection

def _events_block(X, c0, c1, maxd, bd, dt, chan_perm=None):
    """FDMT both signs over the block owning t_c in [c0, c1); returns events and the block's channel stats."""
    n, nch = X.shape
    lead = maxd + 64
    nt = BLOCK + 2 * maxd + 128
    ws = c0 - lead
    a, b = max(0, ws), min(n, ws + nt)
    xb = X[a:b]
    zb, stats = D.normalise(xb, CLIP, IMPULSIVE_FRAC)
    z = np.zeros((nch, nt), dtype=np.float32)
    z[:, a - ws:b - ws] = zb
    own = c1 - c0
    s_d = np.rint(np.arange(maxd) * bd["frac_c"]).astype(np.int64)
    ev = []
    for sign in (1, -1):
        y = D.fdmt(z if sign > 0 else np.ascontiguousarray(z[:, ::-1]), bd["f_min"], bd["f_max"], maxd)
        if sign < 0:
            y = np.ascontiguousarray(y[:, ::-1])
        cs = np.zeros((maxd, nt + 1), dtype=np.float64)
        np.cumsum(y, axis=1, out=cs[:, 1:])
        del y
        jj = np.arange(own, dtype=np.int64)
        for w in WIDTHS:
            box = np.zeros((maxd, nt), dtype=np.float32)
            box[:, w:] = (cs[:, w + 1:] - cs[:, 1:-w]).astype(np.float32)
            idx = lead + jj[None, :] + sign * s_d[:, None] + w // 2
            g = np.take_along_axis(box, idx, axis=1)
            del box
            sub = g[:, ::4]
            med = np.median(sub, axis=1, keepdims=True)
            sd = 1.4826 * np.median(np.abs(sub - med), axis=1, keepdims=True)
            sd[sd <= 0] = np.inf
            s = (g - med) / sd
            s[0] = -np.inf   # DM 0 is removed by the zero-DM filter
            del g
            arg = np.argmax(s, axis=0)
            m = s[arg, jj]
            hit = np.nonzero(m >= SNR_REPORT)[0]
            for j in hit:
                ev.append((c0 + int(j), sign, int(arg[j]), w, float(m[j])))
        del cs
    return ev, stats


def cluster_events(ev: list) -> list[list]:
    """Group events whose time extents [t - w/2, t + w/2] overlap or are within 2 samples."""
    if not ev:
        return []
    ev = sorted(ev, key=lambda e: (e[0], e[1], e[2], e[3]))
    groups, cur, end = [], [ev[0]], ev[0][0] + ev[0][3] / 2
    for e in ev[1:]:
        if e[0] - e[3] / 2 <= end + 2:
            cur.append(e)
            end = max(end, e[0] + e[3] / 2)
        else:
            groups.append(cur)
            cur, end = [e], e[0] + e[3] / 2
    groups.append(cur)
    return groups


def remeasure(X, t_c, dm, w, stats, bd, dt, chan_perm=None) -> dict:
    """Brute-force S/N at (t_c, DM, w): full band, mirror DM, and four sub-bands of the good channels."""
    n, nch = X.shape
    med, sd, good, beta = stats
    maxd = D.max_delay(bd, DM_LIMIT, dt)
    a = t_c - CHECK_HALF - maxd - 64
    b = t_c + CHECK_HALF + maxd + 64
    z = np.zeros((nch, b - a), dtype=np.float32)
    lo, hi = max(0, a), min(n, b)
    z[:, lo - a:hi - a] = D.apply_norm(X[lo:hi], med, sd, good, CLIP, beta=beta)
    gch = np.nonzero(good)[0]
    t_ref = np.arange(t_c - CHECK_HALF, t_c + CHECK_HALF + 1) - a
    groups = [gch] + [g for g in np.array_split(gch, 4)]

    def snr(series):
        cs = np.concatenate([[0.0], np.cumsum(series)])
        box = cs[w:] - cs[:-w]                       # box[i] = sum of series[i .. i+w-1]
        centre = np.arange(len(box)) + (w - 1) / 2.0
        far = np.abs(centre - CHECK_HALF) > 2 * w + 2
        m = np.median(box[far])
        s = 1.4826 * np.median(np.abs(box[far] - m))
        near = np.abs(centre - CHECK_HALF) <= w / 2 + 1
        return float((box[near].max() - m) / s) if s > 0 else 0.0

    fwd = D.dedisperse_at(z, bd["freqs"], bd["f_c"], dm, dt, t_ref, groups)
    mir = D.dedisperse_at(z, bd["freqs"], bd["f_c"], -dm, dt, t_ref, groups[:1])
    sub = [snr(fwd[i]) for i in range(1, 5)]
    pos = np.clip(np.array(sub), 0, None) ** 2
    # without the zero-DM filter: an undispersed broadband impulse is brightest at DM 0
    zr = np.zeros((nch, b - a), dtype=np.float32)
    zr[:, lo - a:hi - a] = D.apply_norm(X[lo:hi], med, sd, good, CLIP, zero_dm=False)
    nf = D.dedisperse_at(zr, bd["freqs"], bd["f_c"], dm, dt, t_ref, groups[:1])
    n0 = D.dedisperse_at(zr, bd["freqs"], bd["f_c"], 0.0, dt, t_ref, groups[:1])
    return {"snr_check": snr(fwd[0]), "snr_mirror": snr(mir[0]), "sub": sub,
            "broadband": bool(sum(s >= SUB_MIN for s in sub) >= SUB_N and pos.sum() > 0
                              and pos.max() <= SUB_FRAC * pos.sum()),
            "snr_nofilt": snr(nf[0]), "snr_zero": snr(n0[0])}


def band_of_meta(meta: dict) -> dict:
    """Band geometry of the decoded channel window (channel 0 = lowest frequency)."""
    a = meta["attrs"]
    w0, w1 = meta.get("chan_window") or [0, int(meta["shape"][2])]
    fch1, foff = float(a["fch1"]), float(a["foff"])
    f = sorted([fch1 + w0 * foff, fch1 + (w1 - 1) * foff])
    return D.band(f[0], f[1], w1 - w0)


def process(seg: dict, scan: dict, X: np.ndarray | None = None, chan_perm=None) -> tuple[list[dict], dict]:
    """Run the pre-registered detection on one fetched segment. X (the decoded, downsampled uint16 array) may be
    given to inject signals (completeness.py) or permute channels (calibrate.py)."""
    meta = seg["meta"]
    if X is None:
        X = bldata.decode(meta, seg["blob"], DS)
    if chan_perm is not None:
        X = np.ascontiguousarray(X[:, chan_perm])
    bd = band_of_meta(meta)
    if X.shape[1] & (X.shape[1] - 1):
        raise ValueError("number of channels must be a power of two")
    dt = float(meta["attrs"]["tsamp"]) * DS
    maxd = D.max_delay(bd, DM_LIMIT, dt)
    dm_per_row = dt / bd["k_band"]
    sg = meta["segment"]
    o0 = max(0, -(-(sg["own0"] - sg["load0"]) // DS))
    o1 = min(X.shape[0], -(-(sg["own1"] - sg["load0"]) // DS))
    ev, blocks = [], []
    for c0 in range(o0, o1, BLOCK):
        c1 = min(o1, c0 + BLOCK)
        e, st = _events_block(X, c0, c1, maxd, bd, dt)
        ev += e
        blocks.append((c0, c1, st))
    dmax = dm_max_star(scan)
    tstart = float(meta["attrs"]["tstart"])
    t0_ds = sg["load0"] // DS
    rows = []
    for grp in cluster_events(ev):
        best = max(grp, key=lambda e: (e[4], -e[0], -e[1], -e[2], -e[3]))
        t, sign, d, w, s = best
        dm = sign * d * dm_per_row
        sig = w * dm_per_row
        dms = [e[1] * e[2] * dm_per_row for e in grp]
        # integer form of DM < -max(1, 3 sigma_DM): the sweep spans more than 3 pulse widths (no rounding edge)
        if sign < 0 and d > NEG_SIGMA * w and dm < -1.0:
            cls = "negative"
        elif sign > 0 and dm > dmax + 3 * sig:
            cls = "excess"
        else:
            cls = "plasma"
        r = {"t_idx": t0_ds + t, "t_s": (t0_ds + t) * dt, "mjd_c": tstart + (t0_ds + t) * dt / 86400.0, "dm": dm,
             "sigma_dm": sig, "width_ms": w * dt * 1e3, "snr": s, "n_events": len(grp), "dm_lo": min(dms),
             "dm_hi": max(dms), "cls": cls, "snr_check": None, "snr_mirror": None, "sub1": None, "sub2": None,
             "sub3": None, "sub4": None, "broadband": None, "direction": None, "snr_nofilt": None,
             "snr_zero": None, "swept": None, "candidate": False, "storm": False}
        if cls != "plasma" and s >= SNR_CUT:
            st = next(b[2] for b in blocks if b[0] <= t < b[1])
            m = remeasure(X, t, dm, w, st, bd, dt)
            r.update(snr_check=m["snr_check"], snr_mirror=m["snr_mirror"], sub1=m["sub"][0], sub2=m["sub"][1],
                     sub3=m["sub"][2], sub4=m["sub"][3], broadband=m["broadband"],
                     direction=m["snr_check"] - m["snr_mirror"] >= DIRECTION_MIN, snr_nofilt=m["snr_nofilt"],
                     snr_zero=m["snr_zero"], swept=m["snr_nofilt"] - m["snr_zero"] >= DIRECTION_MIN)
            # swept (S/N at the DM minus S/N at DM 0, both without the zero-DM filter) is recorded for the
            # vetter only: without the filter the noise is red and the test rejected real injected pulses
            r["candidate"] = bool(m["broadband"] and r["direction"] and m["snr_check"] >= SNR_CHECK_MIN)
        rows.append(r)
    cands = [r for r in rows if r["candidate"]]
    if len(cands) > STORM:
        top = max(cands, key=lambda r: (r["snr"], -r["t_idx"]))
        for r in cands:
            r["storm"] = True
            r["candidate"] = r is top
    masked = float(np.mean([1.0 - b[2][2].mean() for b in blocks])) if blocks else 1.0
    info = {"n_spectra": int(sg["own1"] - sg["own0"]), "t_obs_s": (sg["own1"] - sg["own0"]) * dt / DS,
            "n_events": len(ev), "masked_frac": masked, "dm_max_star": dmax, "f_c": bd["f_c"],
            "f_min": bd["f_min"], "f_max": bd["f_max"], "dt": dt, "max_delay": maxd, "n_blocks": len(blocks)}
    return rows, info


# ------------------------------------------------------------------ shard I/O

def fetch(key: str, scan: dict, k: int, threads: int = 8, parts_dir=None) -> dict:
    return bldata.read_segment(scan["url"], int(scan["size"]), int(scan["n_seg"]), k, DM_LIMIT, N_KEEP,
                               F_CENTRE[scan["band"]], threads, parts_dir)


def source_id(target: str) -> str:
    m = re.match(r"^HIP(\d+)$", target)
    return f"hip:{m.group(1)}" if m else f"bl_target:{target}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.bin and <shard>.meta.json saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched bytes to this folder")
    ap.add_argument("--out", default="out")
    ap.add_argument("--threads", type=int, default=8, help="parallel HTTP range requests")
    ap.add_argument("--scans", help="scan table to use instead of scans.csv + psr_scans.csv (tests)")
    a = ap.parse_args(argv)
    t0 = time.time()
    scan, k = scan_row(a.shard, catalog.read_scans(Path(a.scans)) if a.scans else None)
    if a.input:
        seg = bldata.load_segment(a.input, a.shard)
    else:
        parts = Path(a.save_input or a.out) / f"{a.shard}.parts"   # pieces kept until the shard is fetched
        seg = fetch(a.shard, scan, k, a.threads, parts)
        if a.save_input:
            bldata.save_segment(a.save_input, a.shard, seg)
        for f in sorted(parts.glob("*")):
            f.unlink()
        parts.rmdir()
    t_fetch = time.time() - t0
    rows, info = process(seg, scan)
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="t_idx")
    ra, dec = float(scan["ra"]), float(scan["dec"])
    cands = sorted((r for r in rows if r["candidate"]), key=lambda r: (-r["snr"], r["t_idx"]))
    cands = [canonical.candidate(
        f"{scan['scan']}-{r['t_idx']}", r["snr"], ra, dec, 2000.0, source_id(scan["target"]),
        target=scan["target"], band=scan["band"], scan=scan["scan"], cls=r["cls"], dm=r["dm"],
        sigma_dm=r["sigma_dm"], width_ms=r["width_ms"], mjd_c=r["mjd_c"], f_c_mhz=info["f_c"],
        snr_check=r["snr_check"], snr_mirror=r["snr_mirror"], storm_count=sum(x["storm"] for x in rows) or None,
        url=scan["url"]) for r in cands]
    release = (f"{DATA_RELEASE}; file {scan['url']} (md5 of the whole file {scan['md5']}; segment {k} of {scan['n_seg']} "
               f"read by HTTP range)" + (f"; local inputs {Path(a.input).name}/{a.shard}.*" if a.input else ""))
    ans = canonical.shard_answer(path, info["n_spectra"], cands, release, runtime_s=time.time() - t0,
                                 id_key="id", packages=("numpy", "h5py", "lz4"))
    by = {c: sum(r["cls"] == c for r in rows) for c in ("negative", "excess", "plasma")}
    ans["summary"] = {"n_clusters": len(rows), "n_negative": by["negative"], "n_excess": by["excess"],
                      "n_plasma": by["plasma"], "n_tested": sum(r["snr_check"] is not None for r in rows),
                      "n_candidates": len(cands), "masked_permille": int(round(1000 * info["masked_frac"]))}
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {scan['target']} {scan['band']} band, {info['t_obs_s']:.1f} s owned, "
          f"{info['n_events']} events, {len(rows)} clusters {by}, {ans['summary']['n_tested']} tested, "
          f"{len(cands)} candidates, masked {info['masked_frac']:.3f}, digest {ans['digest']}, "
          f"fetch {t_fetch:.1f} s, total {time.time() - t0:.1f} s")
    if not a.input:
        print("fetch: " + json.dumps({**bldata.stats(), "index_s": seg["meta"]["index_s"],
                                      "fetch_s": seg["meta"]["fetch_s"], "segment_bytes": len(seg["blob"]),
                                      "chan_window": seg["meta"].get("chan_window")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
