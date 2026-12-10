"""Write the offline test fixture from the saved inputs of the test shard (run once, from the search folder):

    python tests/make_fixture.py --input cache --shard vu-000-0110

The fixture (tests/fixtures/fixture.rows.npz and fixture.annot.csv, under 1 MB) holds real Gaia DR4 rows of the test
shard: every outlier and control of the shard plus 3000 other rows chosen by a fixed hash of source_id, and the
archive annotations of the outliers and controls. Gaia DR4 data: CC BY-NC 3.0 IGO.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402

N_EXTRA = 3000


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="cache")
    ap.add_argument("--shard", default="vu-000-0110")
    a = ap.parse_args(argv)
    sid, model, lat, err = search.load_rows(Path(a.input), a.shard)
    annot = search.load_annot(Path(a.input), a.shard) or []
    keep_ids = {int(r["source_id"]) for r in annot}
    u = search.uniform01(sid, 4242)
    extra = np.argsort(u, kind="stable")[:N_EXTRA]
    keep = np.isin(sid, np.array(sorted(keep_ids), dtype=np.int64))
    keep[extra] = True
    idx = np.nonzero(keep)[0]
    out = HERE / "tests" / "fixtures"
    search.save_inputs(out, "fixture", sid[idx], model[idx], lat[idx], err[idx], annot)
    print(f"fixture: {len(idx)} rows ({len(keep_ids)} annotated)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
