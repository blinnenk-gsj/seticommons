"""Checks of what the bycatch table can and cannot see (completeness of this search).

1. Published-cadence recovery: for every cadence in published/price2020_cadences.csv whose target is among the
   names of the given shards, was it found in the archive as a `published` pointing with at least 3 scans? The
   fraction recovered is the completeness of the `published` class (cadences missing from the archive, or whose
   files carry other names or positions, are lost).
2. Injection into the geometry: synthetic stars at known offsets and distances are put into real pointings and run
   through search.star_rows; their EIRP thresholds must equal the analytic value 4 pi d^2 F_min / B(theta), stars
   outside 1.5 x HWHM must be dropped, and the published reference value (price2020breakthrough: GBT S/N 10,
   SEFD 10 Jy, 2.79 Hz, 300 s, 50 pc -> about 2.1e12 W) must be reproduced.

    python completeness.py --input cache --shard t60 -o results
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402


def cadence_recovery(names: list[str], pointings: list[dict]) -> dict:
    # a cadence is expected in this shard only if the shard holds the paper's ON target name itself; names such as
    # HIP25220_OFF, HIP84709_S or HIP111960_R share the base name but are the cadence's OFF positions
    base = {n.upper() for n in names}
    pub = search.load_published()
    want = []
    for (tel, band, b), lst in sorted(pub.items()):
        if b in base:
            want += [(tel, band, b, m, ra, dec) for m, ref, _, ra, dec in lst if not ref.startswith("openseti:")]
    found = []
    for tel, band, b, m, ra, dec in want:
        hit = [p for p in pointings if p["tel"] == tel and p["band"] == band
               and b in {search.base_name(n) for n in p["names"]}
               and search.sep_arcsec(p["ra"], p["dec"], ra, dec) <= search.ON_MATCH_ARCMIN * 60.0
               and any(m - search.CADENCE_BEFORE_D <= x <= m + search.CADENCE_AFTER_D for x in p["mjds"])]
        found.append({"telescope": tel, "band": band, "target": b, "mjd_start": m, "recovered": bool(hit),
                      "n_scans": max((p["n_scans"] for p in hit), default=0)})
    n = len(found)
    k = sum(1 for f in found if f["recovered"] and f["n_scans"] >= 3)
    return {"cadences": n, "recovered_3plus_scans": k, "recovered_any": sum(f["recovered"] for f in found),
            "fraction": (k / n) if n else None, "rows": found}


def geometry_injection(pointings: list[dict], n_per: int = 200, seed: int = 20261209) -> dict:
    rng = random.Random(seed)
    worst, n, dropped_ok = 0.0, 0, 0
    for p in pointings:
        if p["band"] not in {b for (t, b) in search.BANDS if t == p["tel"]}:
            continue
        fc = 0.5 * (p["lo"] + p["hi"])
        fw = search.fwhm_arcmin(p["tel"], fc)
        rmax = search.SEARCH_RADIUS_HWHM * 0.5 * fw
        fmin = search.flux_min(10.0, search.BANDS[(p["tel"], p["band"])]["sefd"], p["chan_hz"], p["t_scan"])
        fake = []
        truth = {}
        for i in range(n_per):
            off = rng.uniform(0, 1.3 * rmax)          # arcmin, some outside the search radius
            pa = rng.uniform(0, 2 * math.pi)
            dist = 10 ** rng.uniform(0.5, 3.5)        # pc
            dec = p["dec"] + off / 60 * math.cos(pa)
            ra = p["ra"] + off / 60 * math.sin(pa) / math.cos(math.radians(p["dec"]))
            sid = 10 ** 15 + i
            fake.append({"source_id": sid, "ra": ra, "dec": dec, "parallax": 1000.0 / dist,
                         "parallax_over_error": 50, "tentative_parallax_bias": 0.0, "pmra": 0.0, "pmdec": 0.0,
                         "phot_g_mean_mag": 12.0, "ref_epoch": search.mjd_to_year(p["mjd_first"])})
            truth[sid] = (search.sep_arcsec(p["ra"], p["dec"], ra, dec) / 60.0, dist)
        rows = {r["source_id"]: r for r in search.star_rows(p, fake, "unsearched", 10.0)}
        for sid, (off, dist) in truth.items():
            if off > rmax:
                dropped_ok += sid not in rows
                continue
            n += 1
            e = 4 * math.pi * (dist * search.PC_M) ** 2 * fmin / search.beam_response(off, fw)
            worst = max(worst, abs(rows[sid]["eirp_min_w"] / e - 1))
    ref = search.eirp_min(50.0, search.flux_min(10.0, 10.0, 2.79, 300.0), 1.0)
    return {"injected_inside": n, "max_relative_error": worst, "outside_dropped": dropped_ok,
            "price2020_gbt_50pc_w": ref, "price2020_quoted_w": 2.1e12}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-o", "--out", default="results")
    a = ap.parse_args(argv)
    inp = search.load_inputs(Path(a.input), a.shard)
    pts = search.build_pointings(inp["records"], inp["headers"])
    res = {"shard": a.shard, "cadence_recovery": cadence_recovery(inp["names"], pts),
           "geometry_injection": geometry_injection(pts)}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"completeness_{a.shard}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    cr, gi = res["cadence_recovery"], res["geometry_injection"]
    print(f"published cadences: {cr['recovered_3plus_scans']}/{cr['cadences']} recovered with >= 3 scans "
          f"({cr['recovered_any']} with any scan); geometry: {gi['injected_inside']} injected, max rel. error "
          f"{gi['max_relative_error']:.2e}, {gi['outside_dropped']} outside dropped; Price 2020 GBT 50 pc check "
          f"{gi['price2020_gbt_50pc_w']:.3g} W (quoted 2.1e12)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
