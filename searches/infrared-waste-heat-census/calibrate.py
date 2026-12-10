"""Calibration of the infrared waste-heat census on the calibration shards (saved inputs, offline).

    python calibrate.py locus  --input dev_cache            # measure the photosphere locus, write locus.py
    python calibrate.py null   --input dev_cache -o results  # excess-statistic null test, held-out halves, budget

Calibration shards: every 32nd level-4 pixel, hpx4-0, hpx4-32, ..., hpx4-3040 (96 shards spread over the sky).
Their inputs are fetched with search.py --save-input (or dev_fetch_many.py) and read from --input.

locus: for each WISE band, the median colour Ks - W at nodes every 0.1 mag in Gaia BP-RP, over the stars within
  +-0.05 mag of the node, widened to +-0.15, +-0.25 or +-0.5 mag where fewer than MIN_N stars fall in the bin
  (W4, with few stars bright enough, is fitted the same way as an offset W3 - W4 from the W3 locus, so that it
  follows the W3 locus where W4 data are too sparse), from main-sequence stars that
  are clean in that band (AllWISE ph_qual A, cc_flags 0, ext_flg 0, nb = 1, no Gaia neighbour in the beam, no
  shared AllWISE source, AllWISE-Gaia offset <= 1 arcsec, RUWE <= 1.4, Ks error <= 0.05 mag, not saturated).
  To avoid Malmquist-type bias at the faint end, stars are selected on their PREDICTED magnitude (Ks minus a
  first-pass locus) being brighter than PRED_MAX, not on the measured W magnitude. The scatter is the robust
  (1.4826 MAD) scatter of the colour, minus the median measurement variance, floored at 0.01 mag.
null: the excess statistic chi on the same stars. With the locus measured on the even-numbered half of the
  calibration shards and applied to the odd half (and vice versa), it reports the fraction of |chi| > 3 against
  the Gaussian 0.27%, and the counts at chi >= 5 (excess) and chi <= -5 (deficit). Deficits have no
  astrophysical cause here, so their count estimates how many excesses noise and model errors make.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fetch    # noqa: E402
import locus    # noqa: E402
import search   # noqa: E402

CAL_KEYS = [f"hpx4-{p}" for p in range(0, 3072, 32)]
NODES = tuple(round(-0.05 + 0.1 * i, 2) for i in range(42))     # bin centres -0.05 ... 4.05
PRED_MAX = {"w1": 13.5, "w2": 13.0, "w3": 10.0, "w4": 6.5}       # predicted magnitude limit for locus stars
HALF_WIDTHS = (0.05, 0.15, 0.25, 0.5)     # bin half-width in BP-RP: the narrowest with at least MIN_N stars
MIN_N = 15                                                     # stars per bin; sparser bins are interpolated
SCATTER_MIN = 0.01


def available(folder) -> list[str]:
    return [k for k in CAL_KEYS if fetch.have_inputs(folder, k)]


def clean_for_locus(rec: dict, band: str) -> bool:
    if search.status_of(rec) != "scored":
        return False
    w, i = rec["wise"], int(band[1]) - 1
    t = rec["tmass"]
    m = search._f(w[f"{band}mpro"])
    return (m is not None and w["ph_qual"][i:i + 1] == "A" and search._f(w[f"{band}sigmpro"]) is not None
            and m >= search.SAT_MAG[band] and (search._f(w[f"{band}sat"]) or 0) == 0
            and w["cc_flags"][i:i + 1] == "0" and (w["ext_flg"] or "0") == "0" and int(search._f(w["nb"]) or 1) == 1
            and (rec["n_neigh12"] if band == "w4" else rec["n_neigh6"]) == 0 and not rec["shared_wise"]
            and (rec["sep_wise"] or 9) <= 1.0 and (rec["ruwe"] or 9) <= 1.4 and t["ph_qual"][2] == "A"
            and (search._f(t["k_msigcom"]) or 9) <= 0.05 and "YSO" not in rec["var_class"].upper())


def collect(folder, keys) -> dict:
    """Per band: list of (bp_rp, Ks - W, measurement variance, predicted-by-placeholder Ks) for locus stars."""
    out = {b: [] for b in search.BANDS}
    for k in keys:
        for rec in search.prepare(fetch.load_inputs(folder, k)):
            for b in search.BANDS:
                if clean_for_locus(rec, b):
                    w, t = rec["wise"], rec["tmass"]
                    ks, mw = float(t["k_m"]), float(w[f"{b}mpro"])
                    var = float(w[f"{b}sigmpro"]) ** 2 + float(t["k_msigcom"]) ** 2
                    out[b].append((rec["bp_rp"], ks - mw, var, ks, k))
    return out


def _median(v):
    v = sorted(v)
    n = len(v)
    return None if n == 0 else (v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2]))


def fit_locus(data: dict, first=None) -> dict:
    """Binned median colour and intrinsic scatter per band. `first` (a locus dict) sets the predicted magnitude
    used for selection; without it a crude first pass uses all stars."""
    res = {}
    for b in search.BANDS:                       # W3 before W4: W4 is fitted as an offset from the W3 locus
        rows = data[b]
        if b == "w4":
            l3 = res["w3"]["locus"]
            rows = [(bprp, col - search.interp(bprp, NODES, l3), var, ks, k) for bprp, col, var, ks, k in rows]
        med, sca, cnt = [], [], []
        for c in NODES:
            for hw in HALF_WIDTHS:
                sel = []
                for bprp, col, var, ks, _k in rows:
                    if abs(bprp - c) > hw:
                        continue
                    if first is not None and ks - search.interp(bprp, first["NODES"], first["LOCUS"][b]) > PRED_MAX[b]:
                        continue
                    sel.append((col, var))
                if len(sel) >= MIN_N:
                    break
            cnt.append(len(sel))
            if len(sel) >= MIN_N:
                m = _median([x[0] for x in sel])
                mad = 1.4826 * _median([abs(x[0] - m) for x in sel])
                mv = _median([x[1] for x in sel])
                med.append(m)
                sca.append(max(math.sqrt(max(mad * mad - mv, 0.0)), SCATTER_MIN))
            else:
                med.append(None)
                sca.append(None)
        # fill sparse bins: linear interpolation between filled neighbours, constant beyond the ends
        idx = [i for i, m in enumerate(med) if m is not None]
        if not idx:
            raise RuntimeError(f"no locus stars in {b}")
        for i in range(len(NODES)):
            if med[i] is None:
                lo = max([j for j in idx if j < i], default=None)
                hi = min([j for j in idx if j > i], default=None)
                if lo is None:
                    med[i], sca[i] = med[hi], sca[hi]
                elif hi is None:
                    med[i], sca[i] = med[lo], sca[lo]
                else:
                    t = (i - lo) / (hi - lo)
                    med[i] = med[lo] + t * (med[hi] - med[lo])
                    sca[i] = max(sca[lo], sca[hi])      # interpolated bins keep the larger scatter
        if b == "w4":
            med = [m + l for m, l in zip(med, res["w3"]["locus"])]
        res[b] = {"locus": [round(x, 4) for x in med], "scatter": [round(x, 4) for x in sca], "n": cnt}
    return {"NODES": NODES, "LOCUS": {b: r["locus"] for b, r in res.items()},
            "SCATTER": {b: r["scatter"] for b, r in res.items()}, "COUNTS": {b: r["n"] for b, r in res.items()}}


def measure(folder, keys) -> dict:
    data = collect(folder, keys)
    first = fit_locus(data)
    return fit_locus(data, first)


def write_locus(lc: dict, keys: list[str], path=HERE / "locus.py") -> None:
    def tup(v):
        return "(" + ", ".join(f"{x:.4f}" if isinstance(x, float) else str(x) for x in v) + ")"
    lines = ['"""Photosphere locus of the infrared waste-heat census: median 2MASS Ks - WISE colour of clean main-sequence',
             f'stars in 0.1-mag bins of Gaia BP-RP, and its intrinsic scatter (mag). Written by `python calibrate.py locus`',
             f'from {len(keys)} calibration shards (every 32nd level-4 pixel); do not edit by hand."""',
             f'SOURCE = "calibrate.py locus on {len(keys)} calibration shards"',
             f"NODES = {tup(lc['NODES'])}"]
    for name in ("LOCUS", "SCATTER", "COUNTS"):
        lines.append(f"{name} = {{")
        for b in search.BANDS:
            lines.append(f'    "{b}": {tup(lc[name][b])},')
        lines.append("}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def use_locus(lc: dict) -> None:
    for k in ("NODES", "LOCUS", "SCATTER"):
        setattr(locus, k, lc[k])


def null_test(folder, keys, lc) -> dict:
    """chi statistics of the locus stars of `keys` with locus `lc` (all bands), plus shard summaries."""
    saved = {k: getattr(locus, k) for k in ("NODES", "LOCUS", "SCATTER")}
    use_locus(lc)
    try:
        stats = {b: {"n": 0, "abs_gt3": 0, "ge5": 0, "le_m5": 0} for b in search.BANDS}
        summ = {"n_sample": 0, "n_scored": 0, "n_excess": 0, "bg_expect_sum": 0.0, **{f"n_{c}": 0 for c in search.CLASSES}}
        for k in keys:
            tables = fetch.load_inputs(folder, k)
            recs = search.prepare(tables)
            neb = search.sky_noise_medians(recs)
            bg = search.Background(tables["density"])
            rows = [search.score(r, neb, bg) for r in recs]
            s = search.summary(rows)
            for key in summ:
                summ[key] += s.get(key, 0)
            for rec, row in zip(recs, rows):
                for b in search.BANDS:
                    if clean_for_locus(rec, b) and row[f"chi_{b}"] is not None:
                        c = row[f"chi_{b}"]
                        st = stats[b]
                        st["n"] += 1
                        st["abs_gt3"] += abs(c) > 3
                        st["ge5"] += c >= 5
                        st["le_m5"] += c <= -5
        for b, st in stats.items():
            st["frac_abs_gt3"] = round(st["abs_gt3"] / st["n"], 5) if st["n"] else None
        summ["bg_expect_sum"] = round(summ["bg_expect_sum"], 3)
        return {"chi": stats, "summary": summ}
    finally:
        for k, v in saved.items():
            setattr(locus, k, v)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("locus", "null"))
    ap.add_argument("--input", default="dev_cache")
    ap.add_argument("-o", "--out", default="results")
    a = ap.parse_args(argv)
    keys = available(a.input)
    print(f"{len(keys)} calibration shards with saved inputs")
    if a.mode == "locus":
        lc = measure(a.input, keys)
        write_locus(lc, keys)
        for b in search.BANDS:
            print(b, "n per bin:", lc["COUNTS"][b])
        print("wrote locus.py")
        return 0
    even, odd = keys[0::2], keys[1::2]
    res = {"keys": keys, "full": null_test(a.input, keys, {"NODES": locus.NODES, "LOCUS": locus.LOCUS,
                                                          "SCATTER": locus.SCATTER}),
           "even_on_odd": null_test(a.input, odd, measure(a.input, even)),
           "odd_on_even": null_test(a.input, even, measure(a.input, odd))}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    p = Path(a.out) / "calibration_null.json"
    p.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    for name in ("full", "even_on_odd", "odd_on_even"):
        print(name, json.dumps(res[name]["chi"]))
        print("   ", json.dumps(res[name]["summary"]))
    print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
