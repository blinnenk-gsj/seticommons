"""Measure the spurious_signal flag limits of the pipeline checks (run once, before any shard; output is fixed in
search.FLAG_MAX and recorded in results/flag_thresholds.json).

For each model, a random sample of its sources (the first N reference members in a fixed hash order: the reference
is itself a random subset) is annotated through TAP with the same query the pipeline uses, and the 99.5th
percentile of phot_g_scanangle_sig24, |phot_g_corr_ipd| and |phot_g_corr_exf| becomes the limit above which an
outlier is flagged. The script also reports how often the fixed checks (few transits, crowding, unreliable G
photometry, unreliable astrometry) fire on random sources, for the control comparison.

    python flag_thresholds.py -n 2000 -o results/flag_thresholds.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_reference   # noqa: E402
import search   # noqa: E402

PCT = 99.5


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("-n", type=int, default=2000)
    ap.add_argument("-o", "--output", default="results/flag_thresholds.json")
    a = ap.parse_args(argv)
    res = {"percentile": PCT, "models": {}}
    for m in search.MODELS:
        sid, _lat, _meta = build_reference.load(m)
        pick = np.sort(sid[np.argsort(search.uniform01(sid, 31), kind="stable")[:a.n]])
        rows = search.fetch_annotations(pick)

        def vals(key, f=lambda r: r):
            out = []
            for r in rows:
                v = search._f(r.get(key))
                if v is not None:
                    out.append(f(v))
            return np.array(out)

        sig = vals("phot_g_scanangle_sig24")
        cip = np.abs(vals("phot_g_corr_ipd"))
        cex = np.abs(vals("phot_g_corr_exf"))
        flags = {"few_transits": 0, "crowded": 0, "unreliable_g_photometry": 0, "unreliable_astrometry": 0}
        for r in rows:
            fl = search.check_flags(r, m)
            for k in ("few_transits", "crowded", "unreliable_g_photometry"):
                flags[k] += k in fl
            flags["unreliable_astrometry"] += search._true(r.get("unreliable_astrometry"))
        d = {"n_sample": int(len(pick)), "n_annotated": len(rows),
             "limits": {"phot_g_scanangle_sig24": round(float(np.percentile(sig, PCT)), 3),
                        "abs_corr_ipd": round(float(np.percentile(cip, PCT)), 4),
                        "abs_corr_exf": round(float(np.percentile(cex, PCT)), 4)},
             "n_values": {"phot_g_scanangle_sig24": int(len(sig)), "abs_corr_ipd": int(len(cip)),
                          "abs_corr_exf": int(len(cex))},
             "quantiles_50_90_99": {"phot_g_scanangle_sig24": np.percentile(sig, [50, 90, 99]).round(3).tolist(),
                                    "abs_corr_ipd": np.percentile(cip, [50, 90, 99]).round(4).tolist(),
                                    "abs_corr_exf": np.percentile(cex, [50, 90, 99]).round(4).tolist()},
             "fixed_check_rates": {k: round(v / max(1, len(rows)), 4) for k, v in flags.items()}}
        res["models"][m] = d
        print(m, json.dumps(d), flush=True)
    Path(a.output).parent.mkdir(parents=True, exist_ok=True)
    Path(a.output).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
