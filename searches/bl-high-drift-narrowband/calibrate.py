"""False-candidate calibration: run the cadence test with the ON and OFF roles swapped.

In the swapped cadence (scan order 2, 1, 4, 3, 6, 5) the three OFF pointings play the ON target and the real ON
scans play the OFFs. A transmitter at the target cannot pass this test, so every 'candidate' it returns is a
false positive of the method (RFI or noise that happens to pass the ON-OFF rule), apart from the very unlikely
case of a real signal from the OFF positions. The pooled rate over the calibration shards fixes EVENT_SNR before
the sweep (rule in preregistration.md).

    python calibrate.py --shard KEY [--input cache] [--out out_cal]
writes out_cal/<KEY>.csv (canonical: the swapped events at every tested threshold) and out_cal/<KEY>.answer.json,
whose summary gives, for each threshold in THRESHOLDS, the number of swapped candidates.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search  # noqa: E402
from opensetikit import canonical  # noqa: E402

THRESHOLDS = (10.0, 15.0, 20.0, 30.0)     # EVENT_SNR values the calibration rule chooses from
SWAP = (1, 0, 3, 2, 5, 4)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input")
    ap.add_argument("--out", default="out_cal")
    ap.add_argument("--threads", type=int, default=6)
    a = ap.parse_args(argv)
    t0 = time.time()
    cad, part, powers, hdrs, win, _ = search.read_shard(a.shard, a.input, None, a.threads)
    search.check_cadence(hdrs)
    r0, _, c0, c1 = win
    kmax = search.kmax_for(hdrs[0], c0, c1, powers[0].shape[0])
    scans = [search.Scan(powers[j], hdrs[j], r0, kmax, "ON" if i % 2 == 0 else "OFF", c0 - r0, c1 - r0)
             for i, j in enumerate(SWAP)]
    rows = [r for r in search.analyse(scans, c0 - r0, c1 - r0, cad["band"]) if r["kind"] == "event"]
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, search.OUT_COLUMNS, id_key="id")
    counts = {f"n_swapped_candidates_snr{int(t)}": sum(r["cls"] == "candidate" and r["snr_comb"] >= t for r in rows)
              for t in THRESHOLDS}
    ans = canonical.shard_answer(path, int(sum(p.size for p in powers)), [], search.DATA_RELEASE + " (roles swapped)",
                                 runtime_s=time.time() - t0, packages=("numpy", "h5py", "hdf5plugin"))
    ans["summary"] = {"n_swapped_events": len(rows), **counts}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard} swapped: {json.dumps(ans['summary'])}, digest {ans['digest']}, {time.time() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
