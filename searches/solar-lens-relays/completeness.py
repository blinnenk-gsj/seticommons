"""Injection-recovery for the solar-lens relay search, on the saved inputs of one shard.

Optical (Pan-STARRS1, SkyMapper): a synthetic relay is placed at a random point of the relay box (distance 550-1000
AU, any aim between apparent and point-ahead position) with a fixed AB magnitude. On every night that covers the
track, it adds one detection per filter observed that night in which it is brighter than that night's limiting
magnitude, at the predicted position plus Gaussian astrometric noise (SIGMA_OPT per axis). The shard's real
detections stay in place, so confusion with stars (the stationary test) and with other movers is included.
Recovered = the linker returns a track-following link with at least two injected detections.

VLASS: a point source of fixed flux density is added to every dated Quick Look cutout at the predicted position
(a Gaussian of the image's restoring beam). Recovered = a track-following VLASS link with at least two injected
peaks.

    python completeness.py --shard s02-Barnard-s-Star --input cache -n 200 -o results
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import search   # noqa: E402

SIGMA_OPT = {"ps1": 0.10, "skymapper": 0.15}   # arcsec per axis
SEED = 20261209


def optical_completeness(key, folder, survey, n, mags, rng):
    inp = search.Inputs(folder, key)
    if survey not in inp.store or not isinstance(inp.store[survey], list):
        return None
    spec = search.load_shard(key)
    tracks = search.make_tracks(spec)
    parse = search.parse_ps1 if survey == "ps1" else search.parse_skymapper
    det, bands = parse(inp.store[survey])
    if len(det["mjd"]) == 0:
        return None
    det, night, mlim = search.prepare_optical(det, bands)
    out = {}
    for name, tr in tracks:
        xy, dist, rad = search.region_distance(tr, det)
        nights = search.covered_nights(night, dist, rad, det)
        on, f_on, res_on, nst = search.on_track(tr, det, night, xy, dist, rad)
        moving = on[nst < search.STATIC_N]
        # epochs to inject: (mjd, night, filter, mlim) = median time of that night's detections in that filter
        epochs = []
        for nt, filts in nights:
            for fl in filts:
                sel = (night == nt) & (det["filt"] == fl)
                epochs.append((float(np.median(det["mjd"][sel])), nt, fl, mlim[(nt, fl)]))
        res_m = {}
        for m in mags:
            rec = 0
            for _ in range(n):
                f = rng.random(2)
                use = [e for e in epochs if m < e[3]]
                if len(use) < 2:
                    continue
                emjd = np.array([e[0] for e in use])
                enight = np.array([e[1] for e in use], dtype=np.int64)
                exy = tr.xy_frac(emjd, np.broadcast_to(f, (len(use), 2))) + rng.normal(0, SIGMA_OPT[survey], (len(use), 2))
                # stationary test of the injected detections against the real ones (and each other)
                all_xy = np.vstack([xy, exy])
                all_mjd = np.concatenate([det["mjd"], emjd])
                all_night = np.concatenate([night, enight])
                idx = np.arange(len(xy), len(all_xy))
                fi, ri = tr.fit(emjd, exy)
                st = search.static_counts(all_xy, all_mjd, all_night, idx, fi, tr, search.TOL_OPT)
                keep = (ri <= search.TOL_OPT) & (st < search.STATIC_N)
                # only real moving detections near this relay's predicted positions can join its link
                pm = tr.xy_frac(det["mjd"][moving], np.broadcast_to(f, (len(moving), 2)))
                mv = moving[np.hypot(*(pm - xy[moving]).T) <= 3 * search.TOL_OPT]
                cand_xy = np.vstack([xy[mv], exy[keep]])
                cand_mjd = np.concatenate([det["mjd"][mv], emjd[keep]])
                cand_night = np.concatenate([night[mv], enight[keep]])
                links = search.link(tr, cand_mjd, cand_xy, cand_night, search.TOL_OPT, search.N_NIGHTS_OPT)
                n0 = len(mv)
                if any(sum(1 for i in mem if i >= n0) >= 2 for mem, *_ in links):
                    rec += 1
            res_m[f"{m:.1f}"] = rec / n
        best = sorted(e[3] for e in epochs)
        out[name] = {"n_epochs": len(epochs), "n_nights": len(nights),
                     "third_deepest_mlim": best[-search.N_NIGHTS_OPT] if len(best) >= search.N_NIGHTS_OPT else None,
                     "recovered_fraction_by_mag": res_m}
        print(survey, name, json.dumps(out[name]), flush=True)
    return out


def vlass_completeness(key, folder, n, fluxes_mjy, rng):
    base = search.Inputs(folder, key)
    if "vlass_planes" not in base.store or not base.arrays:
        return None
    spec = search.load_shard(key)
    tracks = search.make_tracks(spec)
    planes = {p["product"]: p for p in base.store["vlass_planes"]}
    out = {}
    for name, tr in tracks:
        res = {}
        for S in fluxes_mjy:
            rec = 0
            for _ in range(n):
                f = rng.random(2)
                inp = search.Inputs(folder, key)
                inp.allow_missing = True
                inj_pos = []
                for k in list(inp.arrays):
                    if not k.startswith("sci:"):
                        continue
                    prod = k[4:]
                    p = planes[prod]
                    if p["t0"] is None:
                        continue
                    d = 0.5 * (p["t0"] + p["t1"])
                    h = inp.store[k]
                    from archives import SinWCS
                    w = SinWCS(h)
                    sra, sdec = tr.plane.deproject(tr.xy_frac(np.array([d]), f[None])[0])
                    X, Y = w.world_to_pix(sra, sdec)
                    img = inp.arrays[k].astype(np.float64)
                    ny, nx = img.shape
                    bmaj = float(h.get("BMAJ", 2.5 / 3600)) * 3600 / w.pixscale_arcsec
                    bmin = float(h.get("BMIN", bmaj * w.pixscale_arcsec / 3600)) * 3600 / w.pixscale_arcsec
                    s = 0.5 * (bmaj + bmin) / 2.3548
                    yy, xx = np.mgrid[0:ny, 0:nx]
                    img += (S / 1e3) * np.exp(-0.5 * ((xx - X) ** 2 + (yy - Y) ** 2) / s ** 2)
                    inp.arrays[k] = img.astype(np.float32)
                    inj_pos.append(tr.xy_frac(np.array([d]), f[None])[0])
                rows, cands = [], []
                search.vlass(inp, [(name, tr)], rows, cands, {})
                ok = False
                for r in cands:
                    # the link's first member lies near one injected position
                    pxy = tr.plane.project(r["ra"], r["dec"])
                    if min(math.hypot(*(pxy - q)) for q in inj_pos) <= search.TOL_VLASS:
                        ok = True
                rec += ok
            res[f"{S:g}"] = rec / n
            print("vlass", name, S, res[f"{S:g}"], flush=True)
        out[name] = {"recovered_fraction_by_flux_mjy": res}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("-n", type=int, default=200, help="injections per magnitude (optical)")
    ap.add_argument("--n-vlass", type=int, default=20, help="injections per flux density (VLASS)")
    ap.add_argument("-o", "--output", default="results")
    a = ap.parse_args(argv)
    rng = np.random.default_rng(SEED)
    mags = [16.0, 17.0, 18.0, 19.0, 19.5, 20.0, 20.5, 21.0, 21.5, 22.0, 22.5]
    res = {"shard": a.shard, "seed": SEED, "n_per_mag": a.n, "n_per_flux_vlass": a.n_vlass}
    for survey in ("ps1", "skymapper"):
        res[survey] = optical_completeness(a.shard, Path(a.input), survey, a.n, mags, rng)
    res["vlass"] = vlass_completeness(a.shard, Path(a.input), a.n_vlass, [0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 2.0, 5.0], rng)
    p = Path(a.output) / f"completeness_{a.shard}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
