"""Write the offline test fixture (tests/fixtures/): a 60-source subset of the saved inputs of the test shard.

    python make_fixture.py --input cache
"""
import argparse
import csv
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402

KEY = "cc-0102-001-003"
KEEP_ALWAYS = [170408569843874176]   # the test shard's single-flash candidate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="cache")
    a = ap.parse_args()
    lc, vst, meta = search.load_inputs(Path(a.input), KEY)
    rows = {r["source_id"]: r for r in search.score_shard(lc, vst)}
    sample = sorted(s for s, r in rows.items() if search.in_sample(r))
    ctrl = sorted(s for s, r in rows.items() if r["role"] == "control" and r["z_flash"] is not None)
    rng = np.random.default_rng(1)
    keep = set(KEEP_ALWAYS) | set(rng.choice(sample, 24, replace=False).tolist()) \
        | set(rng.choice(ctrl, 30, replace=False).tolist())
    vst_keep = [r for r in vst if int(r["source_id"]) in keep][:]
    vst_keep += [r for r in vst if int(r["source_id"]) not in rows or rows[int(r["source_id"])]["z_flash"] is None][:5]
    m = np.isin(lc["source_id"], np.array(sorted(keep), dtype=np.int64))
    sub = {k: v[m] for k, v in lc.items()}
    out = HERE / "tests" / "fixtures"
    search.save_inputs(out, KEY, sub, vst_keep, meta)
    print(f"{m.sum()} transit rows, {len(keep)} sources, {len(vst_keep)} short-timescale rows; "
          f"{sum(p.stat().st_size for p in out.glob(KEY + '.*')) / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
