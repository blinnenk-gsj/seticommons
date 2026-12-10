"""Injection-recovery for the example search: how much extra G-band variability must a star have to be flagged?

Injects fractional RMS variability (added in quadrature to the star's measured scatter) into stars the search
does not already flag, reruns the detector, and prints the recovery table and the plan's 'completeness' text.

    python example/completeness.py --shard hpx5-4000 --input example/synthetic_shard.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from opensetikit import inject   # noqa: E402
import search   # noqa: E402

AMPLITUDES = [0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2]


def run(key: str, input_csv: str | None = None, n: int = 100, seed: int = 1) -> list[dict]:
    rows = search.load_rows(key, input_csv, search.TOP)
    return inject.recovery_curve(rows, search.inject, search.detect, AMPLITUDES, n_per_amplitude=n, seed=seed,
                                 per_trial=5, id_key="source_id")


def sentence(results: list[dict]) -> str:
    return inject.completeness_sentence(
        results, what="extra G-band variability added in quadrature to the fractional flux scatter of stars that "
                      "pass the cuts", unit="fractional RMS",
        detection_rule="the injected star gets z > 5 in its HR bin")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input")
    ap.add_argument("-n", type=int, default=100, help="injections per amplitude")
    a = ap.parse_args(argv)
    res = run(a.shard, a.input, a.n)
    print(inject.table_markdown(res, "fractional RMS"))
    print()
    print(sentence(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
