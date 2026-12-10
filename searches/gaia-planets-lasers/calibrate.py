"""Check the threshold rule on one shard: is a Gumbel fit to 1,000 control maxima a fair 99.99th percentile?

The pipeline's threshold is the 99.99th percentile of a Gumbel distribution fitted to the maxima of K_CTRL = 1,000
shuffled-velocity control co-adds. This script draws many more controls (default 10,000, a different seed), and
reports: the empirical quantiles against the Gumbel prediction, how many controls exceed the pipeline's threshold
(expected: n x 1e-4), and how much the threshold scatters between independent sets of 1,000 controls.

    python calibrate.py --shard KEY --input cache/spectra -k 10000 -o results
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orbit   # noqa: E402
import search   # noqa: E402
from search import shard_spec   # noqa: E402

SEED = 777


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-k", type=int, default=10000)
    ap.add_argument("-o", "--out", default="results")
    ap.add_argument("--shards-file", default=str(HERE / "shards.json"))
    a = ap.parse_args(argv)
    spec = shard_spec(a.shard, a.shards_file)
    spectra, _ = search.load_spectra(spec, Path(a.input), None)
    usable = search.select_usable(spec, spectra)
    A = search.analyse(usable, spec, n_ctrl=a.k, seed=SEED)
    m = np.asarray(A["ctrl_max"])
    real = search.analyse(usable, spec, seed=orbit.seed_of(a.shard))["threshold"]
    sets = [search.gumbel_threshold(m[i:i + search.K_CTRL])[0] for i in range(0, len(m) - search.K_CTRL + 1,
                                                                               search.K_CTRL)]
    thr_all, mu, beta = search.gumbel_threshold(m)
    q = {}
    for p in (0.9, 0.99, 0.999):
        g = mu - beta * np.log(-np.log(p))
        q[str(p)] = {"empirical": float(np.quantile(m, p)), "gumbel": float(g)}
    res = {"shard": a.shard, "n_controls": int(len(m)), "seed": SEED, "pipeline_threshold": real,
           "threshold_from_all": thr_all, "threshold_per_1000_sets": sets,
           "threshold_scatter": float(np.std(sets, ddof=1)) if len(sets) > 1 else None,
           "n_controls_above_pipeline_threshold": int((m >= real).sum()),
           "expected_above": len(m) * search.P_FALSE, "max_control": float(m.max()), "quantiles": q}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / f"calibration_{a.shard}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
