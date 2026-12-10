"""Blinded case set for the agent-versus-pipeline pilot (docs/PILOT.md), built from the pilot shard's real
Gaia DR4 light curves.

Closed world: each case is one star's light curve and a few catalogue facts, with the identity removed, so the
answer must come from the data given and not from an archive lookup (a planted dip is absent from Gaia's own
archive, so an open-world vetter would correctly call it an artefact). Case types, with the answer that counts as
right:

  real-eb         a real grey dip of a catalogued eclipsing binary from the pilot shard; it falls at a predicted
                  eclipse phase                                   -> known-astrophysical (eclipse)
  planted-clean   a grey box dip planted in a non-variable star    -> unexplained
  planted-var     a grey box dip planted in a catalogued variable at a random time; the star's own variability
                  does not explain it                              -> unexplained
  planted-dust    an ISM-like reddened dip (A_lambda ~ lambda^-1.2) planted in a non-variable star
                                                                   -> known-astrophysical (dust-like reddening)

For each case the pipeline's own verdict is recorded in the key, so the pilot can score the pipeline alone and the
pipeline plus an agent on the same cases.

    python pilot_cases.py --out pilot             # writes pilot/cases/*.csv, pilot/cases.json, pilot/key.json

pilot/key.json is the sealed answer key: it is git-ignored, and pilot/KEY.sha256 records its hash so the key cannot
be changed after agents have answered.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402
from completeness import band_depths   # noqa: E402  (same colour law as the completeness test)

SHARD = "ep-0102-001-003"
SEED = 20261208
N_PLANT = {"planted-clean": 6, "planted-var": 6, "planted-dust": 4}
ANSWER = {"real-eb": "known-astrophysical", "planted-clean": "unexplained", "planted-var": "unexplained",
          "planted-dust": "known-astrophysical"}


def pipeline_verdict(r: dict | None, known: bool) -> str:
    """What the pipeline alone would say: a candidate goes to vetting as 'unexplained'; a periodic grey dip is an
    eclipse ('known-astrophysical'); a coloured dip is 'known-astrophysical' (dust or a star), no dip is 'none'."""
    if r is None or r.get("z_dip") is None or r["z_dip"] < search.Z_CUT:
        return "none"
    if search.is_candidate(r, known):
        return "unexplained"
    if r.get("common_epoch"):
        return "artefact"
    return "known-astrophysical"


def plant(t, bands, t0, dur, depths):
    inside = (t >= t0) & (t <= t0 + dur)
    return {b: (f * np.where(inside, 1 - depths[b], 1.0), e) for b, (f, e) in bands.items()}, inside


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--inputs", default=str(HERE / "cache"))
    ap.add_argument("--out", default=str(HERE / "pilot"))
    a = ap.parse_args(argv)
    lc, sample = search.load_inputs(Path(a.inputs), SHARD)
    rows, ctx, curves = search.score_shard(lc, sample, return_context=True)
    stars = {int(s["source_id"]): s for s in sample}
    byid = {r["source_id"]: r for r in rows}
    rng = np.random.default_rng(SEED)
    cases = []

    for r in rows:                                   # real grey dips of catalogued eclipsing binaries
        if r["colour_class"] == "grey" and r["known_var"] and r.get("periodic") is True:
            cases.append({"type": "real-eb", "sid": r["source_id"], "bands": curves[r["source_id"]][1],
                          "t": curves[r["source_id"]][0], "pipeline": pipeline_verdict(r, True),
                          "planted": None})

    clean = sorted(s for s, r in byid.items() if not r["known_var"] and (r["z_dip"] or 0) < search.Z_CUT)
    var = sorted(s for s, r in byid.items() if r["known_var"] and (r["z_dip"] or 0) < search.Z_CUT)
    want = dict(N_PLANT)
    tries = 0
    while any(want.values()) and tries < 20000:
        tries += 1
        kind = next(k for k, v in want.items() if v)
        pool = var if kind == "planted-var" else clean
        sid = pool[int(rng.integers(len(pool)))]
        if any(c["sid"] == sid for c in cases):
            continue
        t, bands = curves[sid]
        dur = float(rng.choice([3.0, 10.0, 30.0]))
        depth = float(rng.choice([0.15, 0.25, 0.4]))
        t0 = float(rng.uniform(t[0], t[-1] - dur))
        beta = 1.2 if kind == "planted-dust" else 0.0
        nb, inside = plant(t, bands, t0, dur, band_depths(depth, beta))
        if inside.sum() < 2:
            continue
        r = search.analyse_star(t, nb, search.star_mags(stars[sid]), with_fold=True)
        if r is None or r["z_dip"] is None or r["z_dip"] < search.Z_CUT:
            continue
        if not np.any(np.isin(r["run_times"], t[inside])):
            continue                                 # the strongest dip is not the planted one
        ctx.judge(r, sid)
        cases.append({"type": kind, "sid": sid, "bands": nb, "t": t,
                      "pipeline": pipeline_verdict(r, kind == "planted-var"),
                      "planted": {"t0": t0, "duration_d": dur, "depth_g": depth, "beta": beta}})
        want[kind] -= 1

    order = rng.permutation(len(cases))
    out = Path(a.out)
    (out / "cases").mkdir(parents=True, exist_ok=True)
    public, key = [], {}
    for n, i in enumerate(order, 1):
        c = cases[int(i)]
        cid = f"case-{n:02d}"
        s = stars[c["sid"]]
        with open(out / "cases" / f"{cid}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["t_tcb_d", "g_flux", "g_flux_error", "bp_flux", "bp_flux_error", "rp_flux", "rp_flux_error"])
            for k in range(len(c["t"])):
                w.writerow([f"{c['t'][k]:.6f}"] + [f"{c['bands'][b][j][k]:.6g}" for b in ("g", "bp", "rp")
                                                     for j in (0, 1)])
        public.append({"case": cid, "light_curve": f"cases/{cid}.csv", "phot_g_mean_mag": round(float(s["phot_g_mean_mag"]), 3),
                       "bp_rp": round(float(s["bp_rp"]), 3) if s.get("bp_rp") else None,
                       "teff": round(float(s["teff"])) if s.get("teff") else None,
                       "gaia_variability_class": (s.get("phot_variable_best_class") or None),
                       "in_eclipsing_binary_catalogue": bool(str(s.get("eb_source_id") or "").strip())})
        key[cid] = {"type": c["type"], "answer": ANSWER[c["type"]], "pipeline": c["pipeline"],
                    "source_id": str(c["sid"]), "planted": c["planted"]}
    (out / "cases.json").write_bytes(json.dumps({"shard": SHARD, "time_system": "TCB days since JD 2455197.5",
                                                "cases": public}, indent=1).encode("utf-8") + b"\n")
    blob = json.dumps(key, indent=1, sort_keys=True) + "\n"
    (out / "key.json").write_bytes(blob.encode("utf-8"))
    (out / "KEY.sha256").write_bytes((hashlib.sha256(blob.encode()).hexdigest() + "  key.json\n").encode())
    counts = {}
    for v in key.values():
        counts[v["type"]] = counts.get(v["type"], 0) + 1
    right = sum(1 for v in key.values() if v["pipeline"] == v["answer"])
    print(json.dumps({"cases": len(key), "by_type": counts, "pipeline_alone_right": right, "tries": tries}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
