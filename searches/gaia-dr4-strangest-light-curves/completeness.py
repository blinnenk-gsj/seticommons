"""What the census can find: injection-recovery in the latent space and recovery of known rare classes.

The VADE encoders that map a light curve to its latent position are not public, so light curves cannot be injected
directly. Two measurements stand in for it:

1. Displacement injection (test shard, offline). Real sources of the shard (a fixed hash-selected set per model)
   are moved away from their own latent position by a chi distance D, along a random direction in the model's
   active dimensions, in the same whitened units as the score (each step scaled by sqrt(s_d^2 + m_d^2)). A moved
   source is recovered if its score reaches S_CUT and it passes the perturbation test. Recovery against D says how
   far from the populated regions a light curve must sit to be flagged.

2. Planted known rare classes (live TAP). Sources that the Gaia DR4 classifier puts in rare classes
   (R CrB, novae, supernovae, microlensing, BLAP, symbiotic, WR, S Dor; labels from the Ovr and OvrCv
   classifier rows) are scored with the frozen pipeline; the
   fraction that the census flags is the recovery of naturally strange light curves of known kinds.

    python completeness.py --shard vu-000-0110 --input cache -n 2000 -o results
    python completeness.py --rare-classes -o results          # needs network (TAP)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402
import vudata   # noqa: E402

DISTANCES = (0, 2, 4, 6, 8, 10, 12, 15, 20, 30)
RARE_CLASSES = ("RCB", "N", "SN", "MICROLENSING", "BLAP", "SYST", "WR", "SDOR")
SEED_STREAM = 900


def active_dims(ref: search.Reference) -> np.ndarray:
    """Dimensions whose population spread is at least 3 times the median latent error (the others carry no
    information: the model left them at the prior)."""
    y = ref.levels[-1][2]
    return np.std(y, axis=0) >= 3 * np.sqrt(ref.m2)


def stable_score(ref, x, e, sid, model_name):
    w = ref.weights(e)
    s, _ = ref.exact(x, w, sid)
    cnt = np.zeros(len(x), dtype=np.int64)
    for p in range(search.N_PERT):
        sp, _ = ref.exact(x + e * search.normals(sid, p), w, sid)
        cnt += sp >= search.S_CUT_PERT[model_name]
    return s, (s >= search.S_CUT[model_name]) & (cnt >= search.N_PERT_STABLE)


def displacement(key: str, input_dir: Path, n: int, refs: dict, distances=DISTANCES, models=search.MODELS) -> dict:
    sid, model, lat, err = search.load_rows(input_dir, key)
    out = {"shard": key, "distances": list(distances), "models": {}}
    for code, m in enumerate(search.MODELS):
        if m not in models:
            continue
        ref = refs[m]
        rows = np.nonzero(model == code)[0]
        u = search.uniform01(sid[rows], SEED_STREAM)
        pick = rows[np.argsort(u, kind="stable")[:n]]
        pick = pick[np.argsort(sid[pick])]
        s_id, x0, e = sid[pick], lat[pick].astype(np.float64), err[pick].astype(np.float64)
        act = active_dims(ref)
        g = search.normals(s_id, 50)
        g[:, ~act] = 0.0
        g /= np.linalg.norm(g, axis=1, keepdims=True)
        scale = np.sqrt(e ** 2 + ref.m2)
        res = []
        for D in distances:
            s, ok = stable_score(ref, x0 + D * g * scale, e, s_id, m)
            res.append({"D": D, "recovered": float(ok.mean()), "median_score": float(np.median(s))})
            print(f"{m} D={D}: recovered {ok.mean():.3f}, median S {np.median(s):.2f}", flush=True)
        out["models"][m] = {"n": int(len(pick)), "active_dims": int(act.sum()), "recovery": res}
    return out


def quantile_edges(path: Path = HERE / "results" / "pilot_calibration.json") -> dict:
    """Score edges above which a fraction 1e-3 and 1e-4 of each model's sources lie (pilot calibration counts),
    to show where rare classes rank even when they are below the 1e-5 threshold."""
    if not path.exists():
        return {}
    cal = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for m, d in cal["models"].items():
        counts = {float(e): c for e, c in d["S_counts"].items()}
        floor = min(search.CAL_FLOOR[m], search.S_CUT[m])
        for q in ("1e-3", "1e-4"):
            ok = [e for e in sorted(counts) if e >= floor and counts[e] <= float(q) * d["n"]]
            if ok:
                out.setdefault(m, {})[q] = ok[0]
    return out


def rare_classes(refs: dict) -> dict:
    names = ",".join(f"'{c}'" for c in RARE_CLASSES)
    # the best-class labels sit in the one-vs-rest rows (classifier_name Ovr and OvrCv; checked 2026-12-09)
    ids = vudata.tap_query("SELECT source_id, classifier_name, classifier_best_class_name "
                           f"FROM gaiadr4.vari_classifier_result WHERE classifier_best_class_name IN ({names})")
    cls = {}
    for r in sorted(ids, key=lambda r: (int(r["source_id"]), r["classifier_name"])):
        cls.setdefault(int(r["source_id"]), r["classifier_best_class_name"])
    rows = []
    allid = sorted(cls)
    for a in range(0, len(allid), 400):
        part = ",".join(str(i) for i in allid[a:a + 400])
        rows += vudata.tap_query("SELECT source_id, model_name, latent_coordinates, latent_coordinates_error "
                                 f"FROM gaiadr4.vari_unsupervised WHERE source_id IN ({part})")
    out = {"classes": {}, "n_classified": len(cls), "n_with_latent": len(rows), "quantile_edges": quantile_edges()}
    for m in search.MODELS:
        R = sorted((r for r in rows if r["model_name"] == m), key=lambda r: int(r["source_id"]))
        if not R:
            continue
        s_id = np.array([int(r["source_id"]) for r in R], dtype=np.int64)
        x = np.array([vudata.parse_array(r["latent_coordinates"]) for r in R])
        e = np.array([vudata.parse_array(r["latent_coordinates_error"]) for r in R])
        s, ok = stable_score(refs[m], x, e, s_id, m)
        for c in RARE_CLASSES:
            k = np.array([cls[i] == c for i in s_id])
            if k.any():
                d = {"n": int(k.sum()), "flagged": int(ok[k].sum()), "median_score": float(np.median(s[k]))}
                for q, t in out["quantile_edges"].get(m, {}).items():
                    d[f"frac_above_top_{q}"] = round(float(np.mean(s[k] >= t)), 4)
                out["classes"].setdefault(c, {})[m] = d
    for c, d in out["classes"].items():
        print(c, d, flush=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", default="vu-000-0110")
    ap.add_argument("--input", default="cache")
    ap.add_argument("-n", type=int, default=2000, help="injected sources per model")
    ap.add_argument("--rare-classes", action="store_true")
    ap.add_argument("--distances", help="comma-separated chi distances (default: the standard grid)")
    ap.add_argument("--model", choices=search.MODELS, action="append")
    ap.add_argument("-o", "--output", default="results")
    a = ap.parse_args(argv)
    refs = search.load_references()
    Path(a.output).mkdir(parents=True, exist_ok=True)
    if a.rare_classes:
        res = rare_classes(refs)
        name = "rare_classes.json"
    else:
        dist = tuple(float(x) for x in a.distances.split(",")) if a.distances else DISTANCES
        res = displacement(a.shard, Path(a.input), a.n, refs, dist, tuple(a.model or search.MODELS))
        name = f"completeness_{a.shard}.json" if not (a.distances or a.model) else             f"completeness_{a.shard}_{'_'.join(a.model or ['all'])}_extra.json"
    res["thresholds"] = {"S_CUT": search.S_CUT, "S_CUT_PERT": search.S_CUT_PERT}
    (Path(a.output) / name).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
