"""The strangest light curves among Gaia DR4 variable stars: outliers of the gaiadr4.vari_unsupervised latent space
(SETI Commons core search core-gaia-dr4-unsupervised-latent-anomaly-census).

Gaia DR4 places every variable-candidate light curve at an 18-dimensional latent position learned by one of two
variational models (VADE_FAINT, VADE_BRIGHT). This pipeline scores how far each source lies from every populated
region of its model's latent space, keeps the outliers whose status survives perturbation by their own latent
errors, annotates them (and a random control set) from gaia_source, vari_summary and spurious_signal, and sorts each
into a pre-registered class. The exact test and every threshold are in preregistration.md; numbers there and here
must agree.

Score. For source i with latent position x and errors s (18 dims), and a reference point y of the same model:
    d^2(i, y) = sum_d (x_d - y_d)^2 / (s_d^2 + m_d^2)
where m_d is the model's median latent error in dimension d. The score S_i is the distance to the K-th (K = 20)
nearest point of the frozen reference sample (reference/, built by build_reference.py), the source itself excluded.
Because the K-th neighbour within any subset of the reference is at least as far as within the whole reference, a
cascade over nested subsets (every 64th, every 8th, all rows) skips exact work for sources that are clearly inside
populated regions without changing any result.

One shard is a run of consecutive bulk VariUnsupervised files (shards.json; key vu-<first region>-<last region>).

Usage (from this folder):
    python search.py --shard vu-000-0110                         # live: CDN bulk files + Gaia TAP
    python search.py --shard vu-000-0110 --save-input cache      # also keep the inputs for offline reruns
    python search.py --shard vu-000-0110 --fetch-only --save-input cache   # download only (outside a sandbox)
    python search.py --shard vu-000-0110 --input cache           # offline, from the saved inputs
    python search.py --shard vu-000-0110 --input cache --mode calibrate    # score histograms for the calibration phase
Writes out/<shard>.csv (canonical output) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import build_reference   # noqa: E402
import vudata   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("Gaia DR4 (2026-12-02): bulk Variability/VariUnsupervised VOParquet files (cdn.gea.esac.esa.int/Gaia/"
                "gdr4/) and gaiadr4.gaia_source / vari_summary / spurious_signal via the ESA Gaia archive TAP service")
EPOCH = 2017.5               # gaiadr4.gaia_source.ref_epoch
MODELS = vudata.MODELS       # ("VADE_FAINT", "VADE_BRIGHT"); model code 0, 1
K = 20                       # neighbours: score = distance to the K-th nearest reference point
CASCADE = (64, 8, 1)         # nested reference subsets: rows with index % c == 0
# Outlier thresholds on S (per model). PROVISIONAL, from 4 pilot shards (results/pilot_calibration.json); the
# calibration phase replaces them with the pooled 1 - 1e-5 quantile over every shard (preregistration.md).
S_CUT = {"VADE_FAINT": 15.8114, "VADE_BRIGHT": 34.5915}
S_CUT_PERT = {"VADE_FAINT": 15.9945, "VADE_BRIGHT": 33.8041}   # the same quantile of the perturbed score S'
TOP_FRACTION = 1e-5          # the fraction S_CUT is set to select, per model
N_PERT = 10                  # perturbed copies x + s * N(0, 1) per outlier
N_PERT_STABLE = 9            # stable if at least this many perturbed scores reach S_CUT_PERT
SEED = 20261209              # perturbations and the control set are hash functions of (SEED, source_id)
CONTROL_FRAC = {"VADE_FAINT": 2e-5, "VADE_BRIGHT": 3e-4}   # random control set, about 1,900 sources per model
CAL_FLOOR = {"VADE_FAINT": 11.0, "VADE_BRIGHT": 18.0}   # calibration mode: exact scores above this floor (about
                                                       # the top 1e-3 on the pilot shards)
CAL_EDGES = np.round(10 ** np.arange(math.log10(5.0), math.log10(200.0) + 1e-9, 0.005), 6)   # histogram edges

# Pipeline checks on outliers and controls (thresholds: 99.5th percentile of the random reference sample of the
# same model, results/flag_thresholds.json; few transits and crowding are fixed numbers).
N_FOV_MIN = 20               # vari_summary.num_selected_g_fov below this: too few transits
IPD_MULTI_MAX = 10           # gaia_source.ipd_frac_multi_peak above this (per cent): crowded or blended
FLAG_MAX = {                 # model -> column -> upper limit; above it the source is flagged (measured 2026-12-09
                             # on 2000 random sources per model by flag_thresholds.py)
    "VADE_FAINT": {"phot_g_scanangle_sig24": 50.413, "abs_corr_ipd": 0.9589, "abs_corr_exf": 0.9252},
    "VADE_BRIGHT": {"phot_g_scanangle_sig24": 27.594, "abs_corr_ipd": 0.9357, "abs_corr_exf": 0.898},
}
SOS_TABLES = ("agn", "cepheid", "compact_companion", "eclipsing_binary", "flaring_star", "long_period_variable",
              "microlensing", "planetary_transit", "pms_oscillator", "rotation_modulation", "rrlyrae",
              "short_timescale", "yso")
SPOT_CHECK_FRAC = 0.05      # stable outliers classed artefact also go to a vetter with this probability (hash)
CLASSES = ("unstable", "excluded_astrometry", "artefact", "known_class", "unexplained_by_pipeline")

ANNOT_COLUMNS = ["source_id", "ra", "dec", "l", "b", "phot_g_mean_mag", "bp_rp", "parallax", "parallax_over_error",
                 "ruwe", "ipd_frac_multi_peak", "unreliable_astrometry", "unreliable_g_photometry",
                 "phot_variable_best_class", "num_selected_g_fov", "range_mag_g_fov", "phot_g_scanangle_sig24",
                 "phot_g_corr_ipd", "phot_g_corr_exf"] + [f"in_vari_{t}" for t in SOS_TABLES]
OUT_COLUMNS = ["source_id", "model", "score", "score_nn1", "outlier", "n_pert_ok", "stable", "control",
               "phot_g_mean_mag", "bp_rp", "parallax_over_error", "within_1kpc", "num_selected_g_fov",
               "phot_variable_best_class", "sos_tables", "flags", "sky_zone", "class", "candidate"]


def annot_adql(ids) -> str:
    ins = ",".join(str(int(i)) for i in sorted(ids))
    sos = ", ".join(f"s.in_vari_{t}" for t in SOS_TABLES)
    return ("SELECT g.source_id, g.ra, g.dec, g.l, g.b, g.phot_g_mean_mag, g.bp_rp, g.parallax, g.parallax_over_error, "
            "g.ruwe, g.ipd_frac_multi_peak, g.unreliable_astrometry, g.unreliable_g_photometry, "
            f"g.phot_variable_best_class, s.num_selected_g_fov, s.range_mag_g_fov, {sos}, "
            "sp.phot_g_scanangle_sig24, sp.phot_g_corr_ipd, sp.phot_g_corr_exf "
            "FROM gaiadr4.gaia_source AS g "
            "LEFT OUTER JOIN gaiadr4.vari_summary AS s ON s.source_id = g.source_id "
            "LEFT OUTER JOIN gaiadr4.spurious_signal AS sp ON sp.source_id = g.source_id "
            f"WHERE g.source_id IN ({ins}) ORDER BY g.source_id")


# ------------------------------------------------------------------ deterministic hashing and normal deviates

_M64 = np.uint64(0xFFFFFFFFFFFFFFFF)


def splitmix64(x: np.ndarray) -> np.ndarray:
    """SplitMix64 finaliser on uint64 arrays (wrapping arithmetic; identical on every platform)."""
    with np.errstate(over="ignore"):
        z = (np.asarray(x, dtype=np.uint64) + np.uint64(0x9E3779B97F4A7C15)) & _M64
        z = ((z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)) & _M64
        z = ((z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)) & _M64
        return z ^ (z >> np.uint64(31))


def uniform01(sid: np.ndarray, stream: int) -> np.ndarray:
    """A uniform deviate in (0, 1) per source_id for one stream number (53-bit resolution)."""
    with np.errstate(over="ignore"):
        h = splitmix64(splitmix64(np.asarray(sid, dtype=np.int64).astype(np.uint64) ^ np.uint64(SEED))
                       + np.uint64(stream))
    return ((h >> np.uint64(11)).astype(np.float64) + 0.5) / float(1 << 53)


def normals(sid: np.ndarray, draw: int) -> np.ndarray:
    """(n, 18) standard normal deviates for perturbation draw `draw` (Box-Muller on hashed uniforms)."""
    out = np.empty((len(sid), vudata.N_LATENT))
    for d in range(vudata.N_LATENT):
        base = 1_000_000 + 1000 * draw + 2 * d
        u1, u2 = uniform01(sid, base), uniform01(sid, base + 1)
        out[:, d] = np.sqrt(-2.0 * np.log(u1)) * np.cos(2.0 * np.pi * u2)
    return out


def is_control(sid: np.ndarray, model: np.ndarray) -> np.ndarray:
    frac = np.array([CONTROL_FRAC[m] for m in MODELS])[model]
    return uniform01(sid, 7) < frac


# ------------------------------------------------------------------ scoring

class Reference:
    """The frozen reference sample of one model, with its nested cascade subsets."""

    def __init__(self, model: str, ref_dir: Path | None = None):
        sid, lat, meta = build_reference.load(model, ref_dir or build_reference.REF_DIR)
        self.model, self.meta = model, meta
        self.m2 = np.asarray(meta["median_error"], dtype=np.float64) ** 2
        self.levels = []
        for c in CASCADE:
            idx = np.arange(0, len(sid), c)
            y = lat[idx]
            self.levels.append((c, sid[idx], y, y * y))

    def weights(self, err: np.ndarray) -> np.ndarray:
        return 1.0 / (err.astype(np.float64) ** 2 + self.m2)

    def kth(self, x: np.ndarray, w: np.ndarray, sid: np.ndarray, level: int, k: int = K,
            block_bytes: int = 64 << 20) -> tuple[np.ndarray, np.ndarray]:
        """(K-th, 1st) nearest-neighbour distance of each row against one cascade level, self excluded."""
        _c, rsid, y, y2 = self.levels[level]
        n, nr = len(x), len(rsid)
        out_k, out_1 = np.empty(n), np.empty(n)
        if n == 0:
            return out_k, out_1
        bs = max(1, min(n, block_bytes // (8 * nr)))
        pos = np.searchsorted(rsid, sid)
        pos_c = np.minimum(pos, nr - 1)
        self_hit = rsid[pos_c] == sid
        for a in range(0, n, bs):
            b = min(n, a + bs)
            xw = x[a:b] * w[a:b]
            d2 = (np.sum(xw * x[a:b], axis=1)[:, None] + w[a:b] @ y2.T) - 2.0 * (xw @ y.T)
            rows = np.nonzero(self_hit[a:b])[0]
            d2[rows, pos_c[a:b][rows]] = np.inf
            np.maximum(d2, 0.0, out=d2)
            part = np.partition(d2, (0, k - 1), axis=1)
            out_k[a:b], out_1[a:b] = np.sqrt(part[:, k - 1]), np.sqrt(part[:, 0])
        return out_k, out_1

    def exact(self, x, w, sid):
        return self.kth(x, w, sid, len(CASCADE) - 1)

    def screened(self, x, w, sid, floor: float):
        """Exact (S, S1) for rows whose S can reach `floor`; NaN for rows proven below it."""
        alive = np.arange(len(x))
        s_k, s_1 = np.full(len(x), np.nan), np.full(len(x), np.nan)
        for lev in range(len(CASCADE)):
            ub, ub1 = self.kth(x[alive], w[alive], sid[alive], lev)
            if lev == len(CASCADE) - 1:
                s_k[alive], s_1[alive] = ub, ub1
            else:
                alive = alive[ub >= floor]   # the K-th distance in a subset is an upper bound of the true one
        return s_k, s_1


def load_references(ref_dir: Path | None = None) -> dict:
    return {m: Reference(m, ref_dir) for m in MODELS}


def score_rows(sid, model, lat, err, refs: dict, mode: str = "search") -> dict:
    """Scores for one shard. Returns per-row arrays (score, score_nn1, outlier, n_pert_ok) for search mode and the
    histogram counts for calibrate mode."""
    n = len(sid)
    S, S1 = np.full(n, np.nan), np.full(n, np.nan)
    npok = np.full(n, -1, dtype=np.int64)
    ctrl = is_control(sid, model)
    hist = {}
    for code, m in enumerate(MODELS):
        ref = refs[m]
        rows = np.nonzero(model == code)[0]
        if len(rows) == 0:
            continue
        x = lat[rows].astype(np.float64)
        e = err[rows].astype(np.float64)
        w = ref.weights(e)
        floor = S_CUT[m] if mode == "search" else min(CAL_FLOOR[m], S_CUT[m])
        s, s1 = ref.screened(x, w, sid[rows], floor)
        need = np.isnan(s) & ctrl[rows]   # controls always get an exact score
        if need.any():
            s[need], s1[need] = ref.exact(x[need], w[need], sid[rows][need])
        S[rows], S1[rows] = s, s1
        if mode == "search":
            out = np.nonzero(s >= S_CUT[m])[0]
            if len(out):
                cnt = np.zeros(len(out), dtype=np.int64)
                for p in range(N_PERT):
                    xp = x[out] + e[out] * normals(sid[rows][out], p)
                    sp, _ = ref.exact(xp, w[out], sid[rows][out])
                    cnt += sp >= S_CUT_PERT[m]
                npok[rows[out]] = cnt
        else:
            xp = x + e * normals(sid[rows], 0)
            sp, _ = ref.screened(xp, w, sid[rows], min(CAL_FLOOR[m], S_CUT_PERT[m]))
            hist[m] = {"n": int(len(rows)),
                       "S": [int(np.sum(s >= t)) for t in CAL_EDGES],
                       "S_pert": [int(np.sum(sp >= t)) for t in CAL_EDGES]}
    outlier = np.array([S[i] >= S_CUT[MODELS[model[i]]] if not np.isnan(S[i]) else False for i in range(n)])
    return {"score": S, "score_nn1": S1, "outlier": outlier, "n_pert_ok": npok, "control": ctrl, "hist": hist}


# ------------------------------------------------------------------ annotation and classes

def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _true(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "t")


def sky_zone(l, b) -> str:
    """Crowded zones where Gaia photometry is hardest (a flag for vetters, not an exclusion)."""
    if l is None or b is None:
        return ""
    l = l if l <= 180 else l - 360
    if abs(l) <= 10 and abs(b) <= 10:
        return "bulge"
    if math.hypot(l - (-79.5), b - (-32.9)) <= 8:   # LMC (l 280.5, b -32.9)
        return "lmc"
    if math.hypot(l - (-57.2), b - (-44.3)) <= 4:   # SMC (l 302.8, b -44.3)
        return "smc"
    if abs(b) <= 2:
        return "plane"
    return ""


def check_flags(a: dict | None, model: str) -> list[str]:
    """Pipeline artefact flags of one annotated source, in a fixed order."""
    if a is None:
        return ["no_gaia_source_row"]
    fl = []
    nf = _f(a.get("num_selected_g_fov"))
    if nf is None or nf < N_FOV_MIN:
        fl.append("few_transits")
    if _true(a.get("unreliable_g_photometry")):
        fl.append("unreliable_g_photometry")
    ipd = _f(a.get("ipd_frac_multi_peak"))
    if ipd is not None and ipd > IPD_MULTI_MAX:
        fl.append("crowded")
    lim = FLAG_MAX[model]
    sig = _f(a.get("phot_g_scanangle_sig24"))
    if sig is not None and sig > lim["phot_g_scanangle_sig24"]:
        fl.append("scan_angle")
    ci = _f(a.get("phot_g_corr_ipd"))
    if ci is not None and abs(ci) > lim["abs_corr_ipd"]:
        fl.append("ipd_correlated")
    ce = _f(a.get("phot_g_corr_exf"))
    if ce is not None and abs(ce) > lim["abs_corr_exf"]:
        fl.append("excess_flux_correlated")
    return fl


def classify(row: dict, a: dict | None, model: str) -> tuple[str, list[str], str]:
    """(class, flags, sos tables) for an outlier or a control. Order: unstable, excluded_astrometry, artefact,
    known_class, unexplained_by_pipeline (controls skip the stability test)."""
    flags = check_flags(a, model)
    sos = ";".join(t for t in SOS_TABLES if a is not None and _true(a.get(f"in_vari_{t}")))
    if row["outlier"] and not row["stable"]:
        return "unstable", flags, sos
    if a is None or _true(a.get("unreliable_astrometry")):
        return "excluded_astrometry", flags, sos
    if flags:
        return "artefact", flags, sos
    if str(a.get("phot_variable_best_class") or "").strip() or sos:
        return "known_class", flags, sos
    return "unexplained_by_pipeline", flags, sos


def build_rows(sid, model, sc: dict, annot: dict) -> list[dict]:
    rows = []
    keep = np.nonzero(sc["outlier"] | sc["control"])[0]
    for i in keep:
        s_id, m = int(sid[i]), MODELS[int(model[i])]
        r = {"source_id": s_id, "model": m, "score": float(sc["score"][i]), "score_nn1": float(sc["score_nn1"][i]),
             "outlier": bool(sc["outlier"][i]), "control": bool(sc["control"][i]),
             "n_pert_ok": int(sc["n_pert_ok"][i]) if sc["outlier"][i] else None}
        r["stable"] = bool(r["n_pert_ok"] >= N_PERT_STABLE) if r["outlier"] else None
        a = annot.get(s_id)
        cls, flags, sos = classify(r, a, m)
        plx, poe = (_f(a.get("parallax")), _f(a.get("parallax_over_error"))) if a else (None, None)
        r.update(phot_g_mean_mag=_f(a.get("phot_g_mean_mag")) if a else None, bp_rp=_f(a.get("bp_rp")) if a else None,
                 parallax_over_error=poe,
                 within_1kpc=bool(plx is not None and poe is not None and poe >= 5 and plx >= 1.0),
                 num_selected_g_fov=int(_f(a.get("num_selected_g_fov"))) if a and _f(a.get("num_selected_g_fov")) is not None else None,
                 phot_variable_best_class=(a.get("phot_variable_best_class") or "").strip() if a else "",
                 sos_tables=sos, flags=";".join(flags),
                 sky_zone=sky_zone(_f(a.get("l")), _f(a.get("b"))) if a else "", **{"class": cls})
        spot = cls == "artefact" and float(uniform01(np.array([s_id]), 11)[0]) < SPOT_CHECK_FRAC
        r["candidate"] = bool(r["outlier"] and (cls in ("known_class", "unexplained_by_pipeline") or spot))
        rows.append(r)
    return rows


# ------------------------------------------------------------------ shard I/O

def peak_rss_mb() -> float | None:
    """Peak resident memory of this process in MB (Windows working set or Unix ru_maxrss); for the cost report."""
    try:
        if sys.platform == "win32":   # not measured on Windows (the client's safety scan blocks ctypes)
            return None
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / (1e6 if sys.platform == "darwin" else 1e3), 1)
    except Exception:   # noqa: BLE001 - a cost report must never fail a shard
        return None


def shard_spec(key: str) -> dict:
    table = json.loads((HERE / "shards.json").read_text(encoding="utf-8"))
    if key not in table:
        raise KeyError(f"shard {key!r} is not in shards.json")
    return table[key]


def save_inputs(folder: Path, key: str, sid, model, lat, err, annot_rows: list[dict] | None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(folder / f"{key}.rows.npz", source_id=sid, model=model, lat=lat, err=err)
    if annot_rows is not None:
        with open(folder / f"{key}.annot.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=ANNOT_COLUMNS, lineterminator="\n", extrasaction="ignore")
            w.writeheader()
            w.writerows(annot_rows)


def load_rows(folder: Path, key: str):
    z = np.load(Path(folder) / f"{key}.rows.npz")
    return z["source_id"].astype(np.int64), z["model"].astype(np.int8), z["lat"], z["err"]


def load_annot(folder: Path, key: str) -> list[dict] | None:
    p = Path(folder) / f"{key}.annot.csv"
    if not p.exists():
        return None
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fetch_annotations(ids) -> list[dict]:
    ids = sorted(set(int(i) for i in ids))
    out = []
    for a in range(0, len(ids), 400):
        out += vudata.tap_query(annot_adql(ids[a:a + 400]))
    return out


def run(key: str, input_dir: Path | None, save_dir: Path | None, out_dir: Path, mode: str, threads: int,
        refs: dict | None = None) -> dict:
    t0, cpu0 = time.time(), time.process_time()
    info = {}
    if input_dir:
        sid, model, lat, err = load_rows(input_dir, key)
    else:
        (sid, model, lat, err), info = vudata.read_shard(shard_spec(key), threads)
        if save_dir:
            save_inputs(save_dir, key, sid, model, lat, err, None)
    refs = refs or load_references()
    sc = score_rows(sid, model, lat, err, refs, mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{key}.csv"
    counts = {f"n_{m.split('_')[1].lower()}": int(np.sum(model == c)) for c, m in enumerate(MODELS)}
    if mode == "calibrate":
        crow = []
        for m, h in sc["hist"].items():
            crow.append({"id": f"{m}:n", "model": m, "kind": "n", "edge": None, "count": h["n"]})
            for kind in ("S", "S_pert"):
                for t, c in zip(CAL_EDGES, h[kind]):
                    crow.append({"id": f"{m}:{kind}:{t:.6f}", "model": m, "kind": kind, "edge": float(t), "count": c})
        canonical.write_canonical(path, crow, ["id", "model", "kind", "edge", "count"], id_key="id")
        ans = canonical.shard_answer(path, int(len(sid)), [], DATA_RELEASE, runtime_s=time.time() - t0,
                                     packages=("numpy", "pyarrow"))
        ans["summary"] = counts
    else:
        need = np.nonzero(sc["outlier"] | sc["control"])[0]
        annot_rows = load_annot(input_dir, key) if input_dir else None
        if annot_rows is None:
            t1 = time.time()
            annot_rows = fetch_annotations(sid[need]) if len(need) else []
            info["tap_s"] = round(time.time() - t1, 1)
            if save_dir:
                save_inputs(save_dir, key, sid, model, lat, err, annot_rows)
        annot = {int(a["source_id"]): a for a in annot_rows}
        rows = build_rows(sid, model, sc, annot)
        canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="source_id")
        cands = sorted((r for r in rows if r["candidate"]), key=lambda r: (-r["score"], r["source_id"]))
        cand_out = []
        for r in cands:
            a = annot.get(r["source_id"], {})
            cand_out.append(canonical.candidate(
                r["source_id"], r["score"], _f(a.get("ra")), _f(a.get("dec")), EPOCH, f"gaia_dr4:{r['source_id']}",
                model=r["model"], pipeline_class=r["class"], score_nn1=r["score_nn1"], n_pert_ok=r["n_pert_ok"],
                phot_g_mean_mag=r["phot_g_mean_mag"], bp_rp=r["bp_rp"], parallax_over_error=r["parallax_over_error"],
                within_1kpc=r["within_1kpc"], num_selected_g_fov=r["num_selected_g_fov"],
                phot_variable_best_class=r["phot_variable_best_class"], sos_tables=r["sos_tables"],
                sky_zone=r["sky_zone"]))
        ans = canonical.shard_answer(path, int(len(sid)), cand_out, DATA_RELEASE, runtime_s=time.time() - t0,
                                     packages=("numpy", "pyarrow"))
        for grp in ("outlier", "control"):
            for cls in CLASSES:
                n = sum(1 for r in rows if r[grp] and r["class"] == cls)
                if n:
                    counts[f"{grp}_{cls}"] = n
        counts["n_outliers"] = int(sum(r["outlier"] for r in rows))
        counts["n_controls"] = int(sum(r["control"] for r in rows))
        ans["summary"] = counts
    (out_dir / f"{key}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    info.update(wall_s=round(time.time() - t0, 1), cpu_s=round(time.process_time() - cpu0, 1), peak_rss_mb=peak_rss_mb())
    print(f"{key} [{mode}]: {len(sid)} rows {counts}, {ans['n_candidates']} candidates, digest {ans['digest']}, "
          f"{json.dumps(info)}", flush=True)
    return ans


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.rows.npz (and <shard>.annot.csv) saved by --save-input")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--fetch-only", action="store_true",
                    help="download the bulk files into --save-input and stop (the client's data step)")
    ap.add_argument("--out", default="out")
    ap.add_argument("--mode", choices=("search", "calibrate"), default="search")
    ap.add_argument("--threads", type=int, default=6, help="parallel HTTP range requests to the CDN")
    a = ap.parse_args(argv)
    if a.fetch_only:
        if not a.save_input:
            ap.error("--fetch-only needs --save-input")
        (sid, model, lat, err), info = vudata.read_shard(shard_spec(a.shard), a.threads)
        save_inputs(Path(a.save_input), a.shard, sid, model, lat, err, None)
        print(f"{a.shard}: saved {len(sid)} rows, {json.dumps(info)}, peak {peak_rss_mb()} MB")
        return 0
    run(a.shard, Path(a.input) if a.input else None, Path(a.save_input) if a.save_input else None, Path(a.out),
        a.mode, a.threads)
    return 0


if __name__ == "__main__":
    sys.exit(main())
