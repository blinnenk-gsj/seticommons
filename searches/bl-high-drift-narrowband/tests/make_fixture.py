"""Make tests/fixtures/gj699_L_fixture.npz from the saved input of the test shard (search.py --save-input cache).

512 channels starting at channel R0 (about 1640 MHz, between the Iridium and meteorological-satellite bands),
all spectra of the six scans, quantised to 8 bits relative to each channel's median over time.

    python tests/make_fixture.py cache
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bldata  # noqa: E402
import search  # noqa: E402

KEY = "c57457_48006.GJ699.p1"
R0, WIDTH, QSTEP = 82944, 512, 0.0015


def main(cache: str) -> int:
    cad = search.load_cadence(bldata.parse_key(KEY)[0])
    qs, bps, hdrs = [], [], []
    n = None
    for j in range(6):
        rf = bldata.RangeFile(pack=Path(cache) / f"{KEY}.scan{j + 1}.rpk")
        arr, hdr, _ = bldata.read_subband(rf, R0, R0 + WIDTH)
        bp = np.median(arr, axis=0).astype(np.float32)
        q = np.clip(np.rint((arr / bp - 1.0) / QSTEP) + 128, 0, 255).astype(np.uint8)
        qs.append(q)
        bps.append(bp)
        hdrs.append(hdr)
        n = q.shape[0] if n is None else min(n, q.shape[0])
    out = ROOT / "tests" / "fixtures" / "gj699_L_fixture.npz"
    out.parent.mkdir(parents=True, exist_ok=True)
    # scans can differ by a spectrum or two: keep each scan's own length (object arrays are avoided: pad + count)
    np.savez_compressed(out, q=np.array([x[:n] for x in qs]), bp=np.array(bps), qstep=QSTEP, r0=R0,
                        band=cad["band"], hdrs=json.dumps(hdrs))
    print(f"wrote {out} ({out.stat().st_size / 1e3:.0f} kB), {n} spectra x {WIDTH} channels x 6 scans")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "cache"))
