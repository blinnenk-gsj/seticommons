"""Injection-recovery: how often does the detector find a signal of a given strength?

For each amplitude, the harness picks host rows that the detector does not already flag, replaces each with
injector(row, amplitude, rng), runs the detector on the modified table and counts how many hosts come back.
The random stream is reseeded identically for every amplitude (common random numbers), so the same hosts and
the same noise draws are used at each amplitude and the recovery curve is not jagged from sampling alone.

    results = recovery_curve(rows, injector, detector, amplitudes=[...], n_per_amplitude=200, seed=1)
    print(completeness_sentence(results, what="...", unit="..."))
"""
from __future__ import annotations

import math
import random
from typing import Callable, Iterable


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials (95% by default)."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (0.0 if k == 0 else max(0.0, mid - half)), (1.0 if k == n else min(1.0, mid + half))


def recovery_curve(rows: list[dict], injector: Callable, detector: Callable[[list[dict]], set],
                   amplitudes: Iterable[float], n_per_amplitude: int = 100, seed: int = 1,
                   per_trial: int = 1, id_key: str = "id") -> list[dict]:
    """Recovery fraction with a Wilson 95% interval per amplitude.

    per_trial hosts are injected at once in each detector run (keep it small relative to len(rows) so the
    injections do not shift the background the detector compares against)."""
    base = {str(x) for x in detector(rows)}
    hosts = [i for i, r in enumerate(rows) if str(r[id_key]) not in base]
    if len(hosts) < per_trial:
        raise ValueError("not enough rows the detector leaves unflagged to host injections")
    out = []
    for amp in amplitudes:
        rng = random.Random(seed)
        k = n = 0
        while n < n_per_amplitude:
            m = min(per_trial, n_per_amplitude - n)
            picked = rng.sample(hosts, m)
            trial = list(rows)
            for i in picked:
                trial[i] = injector(dict(rows[i]), amp, rng)
            found = {str(x) for x in detector(trial)}
            k += sum(str(rows[i][id_key]) in found for i in picked)
            n += m
        lo, hi = wilson(k, n)
        out.append({"amplitude": amp, "n": n, "recovered": k, "fraction": k / n, "lo95": lo, "hi95": hi})
    return out


def amplitude_at(results: list[dict], fraction: float) -> float | None:
    """Amplitude where the recovery curve first reaches `fraction` (linear interpolation), or None."""
    pts = sorted((r["amplitude"], r["fraction"]) for r in results)
    for (a0, f0), (a1, f1) in zip([(pts[0][0], 0.0)] + pts, pts):
        if f1 >= fraction:
            if f1 == f0 or a1 == a0:
                return a1
            return a0 + (fraction - f0) * (a1 - a0) / (f1 - f0)
    return None


def completeness_sentence(results: list[dict], what: str, unit: str = "", levels=(0.5, 0.9),
                          detection_rule: str = "") -> str:
    """The plan's 'completeness' field: what is injected, how many, the rule and the 50%/90% amplitudes."""
    n = results[0]["n"] if results else 0
    amps = [r["amplitude"] for r in results]
    parts = []
    for lv in levels:
        a = amplitude_at(results, lv)
        parts.append(f"{int(lv * 100)}% recovery at {a:.3g}{(' ' + unit) if unit else ''}" if a is not None
                     else f"{int(lv * 100)}% recovery not reached by {max(amps):.3g}{(' ' + unit) if unit else ''}")
    rule = f" A signal counts as recovered when {detection_rule}." if detection_rule else ""
    return (f"Injection-recovery: {what}, {n} injections at each of {len(amps)} amplitudes from {min(amps):.3g} to "
            f"{max(amps):.3g}{(' ' + unit) if unit else ''}, fixed seed, into stars the search does not already "
            f"flag.{rule} Result on the test shard: {'; '.join(parts)}; highest recovery "
            f"{max(r['fraction'] for r in results):.0%}.")[:1500]


def table_markdown(results: list[dict], unit: str = "") -> str:
    lines = [f"| amplitude{(' (' + unit + ')') if unit else ''} | recovered / injected | fraction | 95% interval |",
             "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['amplitude']:.3g} | {r['recovered']} / {r['n']} | {r['fraction']:.3f} | "
                     f"{r['lo95']:.3f}-{r['hi95']:.3f} |")
    return "\n".join(lines)
