"""Part (b): which Gaia DR4 planet candidates lie in the Earth Transit Zone, and which of those have orbits edge-on to us.

From a host in the Earth Transit Zone (ETZ: ecliptic latitude |beta| < 0.264 deg, Heller & Pudritz 2016) the
Earth is seen to transit the Sun. A companion orbit seen edge-on from here (inclination near 90 deg) means that our
line of sight lies close to that system's orbital plane, where leakage between planets of that system would be
most visible to us (Fan, Wright & Lazio 2025). A host with both is aligned both ways.

    python etz.py                      # reads targets.csv (written by catalog.py), writes results/etz_*.{json,csv}

Counts: the ETZ is compared with 20 control strips of the same width centred at beta = +-1, +-2, ..., +-10 deg.
Gaia's scanning law makes the density of candidates depend on ecliptic latitude, so only nearby strips are used.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
ETZ_HALF_WIDTH = 0.264        # deg
CONTROL_CENTRES = [s * k for k in range(1, 11) for s in (1, -1)]
EDGE_ON_DEG = 5.0             # |i - 90| <= 5 deg (or consistent with 90 within 2 sigma) counts as edge-on


def _f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def poisson_cdf(k: int, lam: float) -> float:
    term, s = math.exp(-lam), 0.0
    for i in range(k + 1):
        s += term
        term *= lam / (i + 1)
    return min(1.0, s)


def main() -> int:
    with open(HERE / "targets.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    # one entry per source (the candidate table lists a few sources twice), sample cuts as pre-registered
    seen, sample = set(), []
    for r in rows:
        if r["source_id"] in seen or r["excluded"] == "true" or _f(r["ecl_lat"]) is None:
            continue
        seen.add(r["source_id"])
        sample.append(r)
    strict = [r for r in sample if r["unreliable_astrometry"] == "false"]
    beta = [_f(r["ecl_lat"]) for r in sample]

    def count(b0, rs=sample):
        return sum(abs(_f(r["ecl_lat"]) - b0) < ETZ_HALF_WIDTH for r in rs)
    n_etz = count(0.0)
    ctrl = {b0: count(b0) for b0 in CONTROL_CENTRES}
    mean_ctrl = sum(ctrl.values()) / len(ctrl)
    etz = []
    for r in sample:
        if abs(_f(r["ecl_lat"])) >= ETZ_HALF_WIDTH:
            continue
        inc, ie = _f(r["inclination_deg"]), _f(r["inclination_error_deg"])
        edge = None
        if inc is not None:
            d = abs(inc - 90.0)
            edge = d <= EDGE_ON_DEG or (ie is not None and d <= 2 * ie)
        etz.append({"source_id": r["source_id"], "gaia_candidate_id": r["gaia_candidate_id"],
                    "known_system": r["known_system"], "origin": r["origin"], "ra": r["ra"], "dec": r["dec"],
                    "ecl_lat": r["ecl_lat"], "phot_g_mean_mag": r["phot_g_mean_mag"], "parallax": r["parallax"],
                    "distance_pc": round(1000 / _f(r["parallax"]), 1) if _f(r["parallax"]) else "",
                    "orbit_solution_type": r["orbit_solution_type"], "period_d": r["period_d"],
                    "inclination_deg": r["inclination_deg"], "inclination_error_deg": r["inclination_error_deg"],
                    "pos_ascending_node_deg": r["pos_ascending_node_deg"], "m2_msun": r["m2_msun"],
                    "edge_on": "" if edge is None else ("true" if edge else "false"),
                    "n_harps": r["n_harps"], "n_espresso": r["n_espresso"], "coadd": r["coadd"],
                    "radio_coverage": r["radio_coverage"]})
    etz.sort(key=lambda r: (r["edge_on"] != "true", abs(float(r["ecl_lat"]))))
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    with open(out / "etz_targets.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(etz[0].keys()) if etz else ["source_id"], lineterminator="\n")
        w.writeheader()
        w.writerows(etz)
    summary = {
        "sample": len(sample), "sample_strict_unreliable_astrometry_false": len(strict),
        "candidate_rows": len(rows), "etz_half_width_deg": ETZ_HALF_WIDTH, "n_etz": n_etz,
        "n_etz_strict": count(0.0, strict),
        "control_strips": {f"{b0:+d}": n for b0, n in sorted(ctrl.items())}, "control_mean": round(mean_ctrl, 2),
        "etz_over_control": round(n_etz / mean_ctrl, 3) if mean_ctrl else None,
        "p_low_poisson": round(poisson_cdf(n_etz, mean_ctrl), 4),
        "p_high_poisson": round(1 - poisson_cdf(n_etz - 1, mean_ctrl), 4) if n_etz else 1.0,
        "n_etz_with_orbit": sum(1 for r in etz if r["orbit_solution_type"]),
        "n_etz_edge_on": sum(1 for r in etz if r["edge_on"] == "true"),
        "n_etz_with_eso_spectra": sum(1 for r in etz if int(r["n_harps"]) + int(r["n_espresso"]) > 0),
        "n_etz_coadded": sum(1 for r in etz if r["coadd"] == "true"),
        "radio_coverage": "not checked: needs the per-pointing limits of core search core-bl-per-pointing-bycatch-eirp-limits",
    }
    (out / "etz_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
