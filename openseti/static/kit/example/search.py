"""Example catalogue-tier search: Gaia DR4 stars whose G-band photometric scatter is anomalous for their place
on the HR diagram.

Metric. For a Gaia source, phot_g_mean_flux_error is the scatter of its G-band epoch fluxes divided by
sqrt(phot_g_n_obs), so sqrt(phot_g_n_obs) / phot_g_mean_flux_over_error is the fractional (RMS / mean) scatter
of its G photometry. Noise sets most of that scatter and depends on apparent magnitude, so the test works on
    log_frac = log10(fractional scatter)
    resid    = log_frac - median(log_frac of stars in the same 1-mag G bin)
    z        = (resid - median(resid in the HR bin)) / (1.4826 * MAD(resid in the HR bin))
with HR bins of 0.25 mag in BP-RP and 0.5 mag in M_G = G + 5 log10(parallax / mas) - 10. A star is a
candidate if z > 5 in a bin with at least 15 stars. Stars Gaia already flags as VARIABLE and stars with
RUWE > 1.4 are excluded; a candidate that turns out to be a known variable is a vetting outcome, not a
discovery.

Usage (from the kit root):
    python example/search.py --shard hpx5-4000                 # fetch the shard from the Gaia archive (TAP)
    python example/search.py --shard hpx5-4000 --input example/synthetic_shard.csv   # offline
    python example/search.py --shard hpx5-4000 --save-input shard.csv   # fetch once, rerun offline later
Writes out/<shard>.csv (canonical output, one row per scored star) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opensetikit import canonical, sky, tap   # noqa: E402
from opensetikit.plan import shard_spec   # noqa: E402

DATA_RELEASE = "Gaia DR4 gaiadr4.gaia_source via the ESA Gaia archive TAP service"
EPOCH = 2017.5   # Gaia DR4 reference epoch (Julian year)
COLUMNS = ("source_id, ra, dec, phot_g_mean_mag, bp_rp, parallax, parallax_over_error, phot_g_n_obs, "
           "phot_g_mean_flux_over_error, phot_variable_flag, ruwe")
TOP = 2000            # rows per shard: the lowest source_ids in the pixel that pass the cuts
Z_CUT, MIN_BIN = 5.0, 15
G_STEP, COLOR_STEP, MAG_STEP = 1.0, 0.25, 0.5
OUT_COLUMNS = ["source_id", "phot_g_mean_mag", "bp_rp", "abs_g", "log_frac", "resid", "z", "candidate"]


def adql(spec: dict, top: int = TOP) -> str:
    return (f"SELECT TOP {top} {COLUMNS} FROM gaiadr4.gaia_source WHERE {sky.adql_where(spec)} "
            "AND parallax_over_error > 10 AND ruwe <= 1.4 AND unreliable_astrometry = 'false' AND phot_g_n_obs > 0 AND phot_g_mean_flux_over_error > 0 "
            "AND bp_rp IS NOT NULL AND (phot_variable_flag IS NULL OR phot_variable_flag <> 'VARIABLE') "
            "ORDER BY source_id")


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def prepare(rows: list[dict]) -> list[dict]:
    """Apply the cuts (again, for local files) and compute the metric. Returns parsed stars."""
    out = []
    for r in rows:
        g, c, plx, poe = _f(r.get("phot_g_mean_mag")), _f(r.get("bp_rp")), _f(r.get("parallax")), _f(r.get("parallax_over_error"))
        n, foe, ruwe = _f(r.get("phot_g_n_obs")), _f(r.get("phot_g_mean_flux_over_error")), _f(r.get("ruwe"))
        if None in (g, c, plx, poe, n, foe, ruwe) or poe <= 10 or ruwe > 1.4 or n <= 0 or foe <= 0 or plx <= 0:
            continue
        if str(r.get("phot_variable_flag") or "").strip() == "VARIABLE":
            continue
        out.append({"source_id": int(r["source_id"]), "ra": _f(r.get("ra")), "dec": _f(r.get("dec")),
                    "phot_g_mean_mag": g, "bp_rp": c, "abs_g": g + 5 * math.log10(plx) - 10,
                    "log_frac": math.log10(math.sqrt(n) / foe)})
    return out


def score(stars: list[dict]) -> list[dict]:
    """Adds resid, z (None if the star's bins are too small) and candidate to each star."""
    gbins = defaultdict(list)
    for s in stars:
        gbins[math.floor(s["phot_g_mean_mag"] / G_STEP)].append(s)
    for members in gbins.values():
        med = statistics.median(s["log_frac"] for s in members) if len(members) >= MIN_BIN else None
        for s in members:
            s["resid"] = None if med is None else s["log_frac"] - med
    hr = defaultdict(list)
    for s in stars:
        if s["resid"] is not None:
            hr[(math.floor(s["bp_rp"] / COLOR_STEP), math.floor(s["abs_g"] / MAG_STEP))].append(s)
    for s in stars:
        s["z"], s["candidate"] = None, False
    for members in hr.values():
        if len(members) < MIN_BIN:
            continue
        med = statistics.median(s["resid"] for s in members)
        mad = statistics.median(abs(s["resid"] - med) for s in members)
        if mad <= 0:
            continue
        for s in members:
            s["z"] = (s["resid"] - med) / (1.4826 * mad)
            s["candidate"] = s["z"] > Z_CUT
    return stars


def detect(rows: list[dict]) -> set:
    """Source ids flagged as candidates (used by the injection-recovery script)."""
    return {s["source_id"] for s in score(prepare(rows)) if s["candidate"]}


def inject(row: dict, amplitude: float, rng) -> dict:
    """Add `amplitude` of fractional RMS variability in quadrature to the star's G-band scatter."""
    n, foe = float(row["phot_g_n_obs"]), float(row["phot_g_mean_flux_over_error"])
    frac = math.sqrt(n) / foe
    row["phot_g_mean_flux_over_error"] = math.sqrt(n) / math.sqrt(frac * frac + amplitude * amplitude)
    return row


def load_rows(key: str, input_csv: str | None, top: int) -> list[dict]:
    spec = shard_spec(key)
    if input_csv:
        rows = tap.read_csv(input_csv)
    else:
        rows = tap.tap_sync(adql(spec, top))
    lo, hi = spec["source_id_min"], spec["source_id_max"]
    return [r for r in rows if lo <= int(r["source_id"]) <= hi]   # keep only this shard's sources


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="local CSV with the gaia_source columns instead of a TAP query")
    ap.add_argument("--out", default="out")
    ap.add_argument("--top", type=int, default=TOP)
    ap.add_argument("--save-input", help="also save the fetched rows to this CSV, to rerun offline with --input")
    a = ap.parse_args(argv)
    t0 = time.time()
    rows = load_rows(a.shard, a.input, a.top)
    if a.save_input and rows:
        with open(a.save_input, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    stars = score(prepare(rows))
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, stars, OUT_COLUMNS, id_key="source_id")
    cands = sorted((s for s in stars if s["candidate"]), key=lambda s: (-s["z"], s["source_id"]))
    cands = [canonical.candidate(s["source_id"], s["z"], s["ra"], s["dec"], EPOCH, f"gaia_dr4:{s['source_id']}",
                                 phot_g_mean_mag=s["phot_g_mean_mag"], bp_rp=s["bp_rp"], abs_g=s["abs_g"],
                                 frac_scatter=10 ** s["log_frac"]) for s in cands]
    release = DATA_RELEASE + (f" (local file {Path(a.input).name})" if a.input else "")
    ans = canonical.shard_answer(path, len(rows), cands, release, runtime_s=time.time() - t0)
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {len(rows)} rows, {sum(s['z'] is not None for s in stars)} scored, "
          f"{len(cands)} candidates, digest {ans['digest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
