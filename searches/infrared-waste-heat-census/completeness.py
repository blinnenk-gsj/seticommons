"""Injection-recovery and population limits for the infrared waste-heat census (offline, from saved inputs).

    python completeness.py --shard hpx4-1000 --input cache -o results          # inject into the test shard
    python completeness.py --calibration dev_cache -o results                   # project limits from 96 shards

Injection. For each re-emission temperature T (150, 300, 600 K) and each gamma on a log grid (1e-6 to 1, 0.25
dex), every scored star of the shard gets the flux a swarm of that gamma would add to each AllWISE band,
gamma * F_bol * K_b(T) (search.BAND_K). The catalogue row is changed as the AllWISE pipeline would report the
brighter source: flux errors are kept in Jy, magnitude errors, S/N and ph_qual (A >= 10, B >= 3, C >= 2, else U)
follow. Non-detections are treated as a source at the predicted photosphere with noise sigma = (95% upper
limit)/2. A band pushed past saturation is dropped, as the pipeline does. The whole shard is then re-scored with
search.py unchanged, and a star counts as recovered if it becomes a clean candidate. This checks the analytic
per-star threshold gamma_det (search.py) against the end-to-end pipeline: the two must agree star by star.

Population limit. With no unexplained candidate, the fraction of stars hosting a swarm of at least gamma at T is
below 3 / N_eff(gamma, T) (95%, Poisson), where N_eff is the number of scored stars whose gamma_det(T) <= gamma.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fetch    # noqa: E402
import search   # noqa: E402

GAMMAS = tuple(10.0 ** (-6 + 0.25 * i) for i in range(25))     # 1e-6 ... 1


def _qual(snr: float) -> str:
    return "A" if snr >= 10 else "B" if snr >= 3 else "C" if snr >= 2 else "U"


def inject(tables: dict, gamma: float, j: int) -> dict:
    """A copy of the shard's tables with a swarm of `gamma` at TEMPS[j] added to every scored star."""
    t2 = copy.deepcopy(tables)
    recs = {r["source_id"]: r for r in search.prepare(tables)}
    by_sid = {}
    for row in t2["allwise"]:
        by_sid.setdefault(int(row["sid"]), []).append(row)
    for sid, rec in recs.items():
        if search.status_of(rec) != "scored":
            continue
        ks = float(rec["tmass"]["k_m"])
        fbol = search.FBOL0 * 10.0 ** (-0.4 * (ks + search.bc_ks(rec["bp_rp"])))
        for row in by_sid.get(sid, []):
            q = list(row["ph_qual"])
            for b in search.BANDS:
                i = int(b[1]) - 1
                m = search._f(row[f"{b}mpro"])
                if m is None or q[i] not in "ABCU":
                    continue
                add = gamma * fbol * search.BAND_K[b][j]
                sig = search._f(row[f"{b}sigmpro"])
                if q[i] != "U" and sig is not None:
                    f = search.mag_to_jy(b, m)
                    s = f * search.LN10_4 * sig
                else:
                    s = search.mag_to_jy(b, m) / 2.0
                    f = search.mag_to_jy(b, search.photosphere(b, ks, rec["bp_rp"])[0])
                f2 = f + add
                snr = f2 / s
                if snr >= 2:
                    row[f"{b}mpro"] = f"{search.jy_to_mag(b, f2):.6f}"
                    row[f"{b}sigmpro"] = f"{s / (f2 * search.LN10_4):.6f}"
                    q[i] = _qual(snr)
                else:
                    row[f"{b}mpro"] = f"{search.jy_to_mag(b, max(f2 + 2 * s, search.mag_to_jy(b, m))):.6f}"
                    row[f"{b}sigmpro"] = ""
                    q[i] = "U"
                row[f"{b}snr"] = f"{snr:.3f}"
            row["ph_qual"] = "".join(q)
    return t2


def run_injections(tables: dict) -> dict:
    base = {r["source_id"]: r for r in search.score_shard(tables)}
    scored = [s for s, r in base.items() if r["status"] == "scored"]
    out = {"n_scored": len(scored), "n_candidates_before": sum(1 for s in scored if base[s]["candidate"]), "grid": []}
    for j, T in enumerate(search.TEMPS):
        for g in GAMMAS:
            rows = {r["source_id"]: r for r in search.score_shard(inject(tables, g, j))}
            rec = [s for s in scored if rows[s]["candidate"]]
            ana = [s for s in scored if base[s][f"gdet_{T}"] is not None and base[s][f"gdet_{T}"] <= g]
            agree = sum(1 for s in scored if (s in set(rec)) == (s in set(ana)))
            lost_sat = sum(1 for s in scored if rows[s]["status"] != "scored")
            out["grid"].append({"T": T, "gamma": g, "recovered": len(rec), "analytic": len(ana),
                                "agree_frac": round(agree / max(len(scored), 1), 5), "changed_status": lost_sat})
            print(f"T={T} gamma={g:.2e}: recovered {len(rec)}/{len(scored)}, analytic {len(ana)}, "
                  f"agreement {agree}/{len(scored)}", flush=True)
    return out


def limits_from_rows(rows: list[dict], scale: float = 1.0) -> dict:
    """N_eff(gamma, T) from gamma_det, and the 95% limit 3/N_eff, optionally scaled (projection)."""
    # stars that already show a significant excess (any class) are not counted: they are vetted one by one, and a
    # swarm hidden behind an existing excess is not something this search could have flagged
    sc = [r for r in rows if r["status"] == "scored" and r["excess_class"] == "none"]
    out = {}
    for T in search.TEMPS:
        gd = sorted(r[f"gdet_{T}"] for r in sc if r[f"gdet_{T}"] is not None)
        g95 = sorted(r[f"gamma95_{T}"] for r in sc if r[f"gamma95_{T}"] is not None)
        pts = []
        for g in GAMMAS:
            n = sum(1 for x in gd if x <= g) * scale
            pts.append({"gamma": g, "n_eff": round(n, 1), "f95": (3.0 / n) if n > 0 else None})
        q = lambda v, p: v[min(len(v) - 1, int(p * len(v)))] if v else None   # noqa: E731
        out[T] = {"points": pts, "gamma95_quantiles": {p: q(g95, p) for p in (0.1, 0.25, 0.5, 0.75, 0.9)},
                  "gdet_quantiles": {p: q(gd, p) for p in (0.1, 0.25, 0.5, 0.75, 0.9)}}
    return out


def table_md(lim: dict, title: str) -> str:
    lines = [f"### {title}", "", "| gamma | " + " | ".join(f"N_eff {T} K | f95 {T} K" for T in search.TEMPS) + " |",
             "|---|" + "---|---|" * len(search.TEMPS)]
    for i, g in enumerate(GAMMAS):
        if i % 2:
            continue
        cells = []
        for T in search.TEMPS:
            p = lim[T]["points"][i]
            cells += [f"{p['n_eff']:.0f}", "-" if p["f95"] is None else f"{p['f95']:.2g}"]
        lines.append(f"| {g:.0e} | " + " | ".join(cells) + " |")
    lines.append("")
    for T in search.TEMPS:
        q = lim[T]["gamma95_quantiles"]
        lines.append(f"- gamma_95 at {T} K, quantiles 10/25/50/75/90%: "
                     + ", ".join("-" if v is None else f"{v:.2g}" for v in q.values()))
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard")
    ap.add_argument("--input", default="cache")
    ap.add_argument("--calibration", help="folder with saved calibration-shard inputs: project the full search")
    ap.add_argument("-o", "--out", default="results")
    ap.add_argument("--n-shards", type=int, default=3072)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.shard:
        tables = fetch.load_inputs(a.input, a.shard)
        res = run_injections(tables)
        rows = search.score_shard(tables)
        res["limits_shard"] = limits_from_rows(rows)
        (out / f"completeness_{a.shard}.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        (out / f"completeness_{a.shard}.md").write_text(
            f"# Completeness on {a.shard}\n\n{res['n_scored']} scored stars; analytic gamma_det agrees with "
            f"end-to-end injection for a fraction {min(x['agree_frac'] for x in res['grid']):.4f} of stars or more "
            f"in every grid cell.\n\n" + table_md(res["limits_shard"], f"Test shard {a.shard} alone"), encoding="utf-8")
        print(f"wrote {out / f'completeness_{a.shard}.json'}")
    if a.calibration:
        import calibrate
        keys = calibrate.available(a.calibration)
        rows = []
        n_sample = 0
        for k in keys:
            t = fetch.load_inputs(a.calibration, k)
            n_sample += len(t["sample"])
            rows += search.score_shard(t)
        scale = a.n_shards / len(keys)
        lim = limits_from_rows(rows, scale)
        res = {"keys": keys, "n_sample": n_sample, "n_scored": sum(1 for r in rows if r["status"] == "scored"),
               "scale": scale, "limits_projected": lim}
        (out / "limits_projected.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        (out / "limits_projected.md").write_text(
            f"# Projected population limits\n\n{len(keys)} calibration shards: {n_sample} sample stars, "
            f"{res['n_scored']} scored; scaled by {scale:.1f} to {a.n_shards} shards.\n\n"
            + table_md(lim, "Full search, projected (no unexplained candidate)"), encoding="utf-8")
        print(f"wrote {out / 'limits_projected.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
