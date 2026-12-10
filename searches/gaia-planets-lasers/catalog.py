"""Step 1 of the search (run once by the plan's author; its outputs are committed with the code):
build the target table of all Gaia DR4 planet candidates and the shard list of the planet-frame co-adds.

    python catalog.py                    # queries Gaia DR4 TAP and ESO TAP, writes targets.csv and the shards
    python catalog.py --cache cache/catalog   # reuse saved query results (default folder)

Writes
  targets.csv                one row per row of gaiadr4.gaia_exoplanet_candidates (9,595): position, ecliptic
                             latitude, the orbit used, companion mass and velocity amplitude, number of archival
                             HARPS/ESPRESSO spectra, whether the host is co-added
  shard_specs.json           every co-add shard: key, spec (host, orbit, the exact list of ESO spectra), size_mb
  plan.json (search.shards)  the same list, written into the plan the kit builds from

The selection rules are the pre-registered ones (preregistration.md, "Sample"); the constants are below.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

import archives
import orbit

HERE = Path(__file__).resolve().parent

# ------------------------------------------------------------------ pre-registered selection constants
ORBIT_TYPES = ("AstroSpectroSB1", "Orbital", "OrbitalAlternative")   # in order of preference
EXCLUDED_COMMENTS = ("REJECTED", "SPURIOUS")
E_MAX = 0.95
MATCH_ARCSEC = 8.0          # ESO pointing within 8" of the host (at J2000 or at the observation epoch)
SNR_MIN = 10.0              # ESO ObsCore snr of a spectrum
SIGMA_V_MAX = 15.0          # km/s: Monte Carlo 1-sigma of the predicted companion velocity at the spectrum's epoch
BLOCK_MAX = 80              # spectra per shard (about 430 MB of HARPS files)
BLOCK_MIN = 20              # a shard needs at least this many spectra
HOST_MIN = 30               # a host is co-added only if it has at least this many usable spectra
V_RMS_MIN = 5.0             # km/s: a shard's predicted companion velocities must scatter by at least this much
                            # (about two HARPS line widths), or the companion frame cannot be told from the star's
M1_DEFAULT, M1_DEFAULT_ERR = 1.0, 0.3   # when nss_masses gives no m1
HARPS_FIBRE_MJD = 57170.0   # HARPS fibre upgrade (end of May 2015): spectra before and after are never co-added together
MB_PER_SPECTRUM = {"HARPS": 5.3, "ESPRESSO": 4.6}
ETZ_HALF_WIDTH = 0.264      # deg, Earth Transit Zone |ecliptic latitude| (Heller & Pudritz 2016)

CAND_ADQL = ("SELECT c.source_id, c.gaia_candidate_id, c.gaia_confirmed_id, c.known_system, c.origin, "
             "c.solution_type AS cand_solution_type, c.comments, g.ra, g.dec, g.ref_epoch, g.parallax, "
             "g.parallax_error, g.pmra, g.pmdec, g.ecl_lat, g.ecl_lon, g.phot_g_mean_mag, g.grvs_mag, g.bp_rp, "
             "g.ruwe, g.unreliable_astrometry, g.radial_velocity, g.radial_velocity_error, g.teff, g.logg "
             "FROM gaiadr4.gaia_exoplanet_candidates AS c "
             "LEFT OUTER JOIN gaiadr4.gaia_source AS g ON g.source_id = c.source_id")
NSS_ADQL = ("SELECT n.source_id, n.solution_id, n.solution_type, n.subtype, n.bit_index, n.significance, n.flags, "
            "n.period, n.period_error, n.t_periastron, n.t_periastron_error, n.eccentricity, n.eccentricity_error, "
            "n.inclination, n.inclination_error, n.arg_periastron, n.arg_periastron_error, n.pos_ascending_node, "
            "n.pos_ascending_node_error, n.semi_major_axis, n.semi_major_axis_error, n.parallax, n.parallax_error, "
            "n.semi_amplitude_primary, n.semi_amplitude_primary_error, n.center_of_mass_velocity, n.correlations "
            "FROM gaiadr4.nss_two_body_orbit AS n "
            "JOIN gaiadr4.gaia_exoplanet_candidates AS c ON c.source_id = n.source_id")
MASS_ADQL = ("SELECT m.source_id, m.solution_id, m.m1, m.m1_lower, m.m1_upper, m.m2, m.m2_lower, m.m2_upper, "
             "m.combination_method, m.flag FROM gaiadr4.nss_masses AS m "
             "JOIN gaiadr4.gaia_exoplanet_candidates AS c ON c.source_id = m.source_id")
ESO_ADQL = ("SELECT dp_id, s_ra, s_dec, t_min, t_exptime, snr, access_estsize, instrument_name FROM ivoa.ObsCore "
            "WHERE instrument_name IN ('HARPS','ESPRESSO') AND dataproduct_type='spectrum'")


def _f(v, default=None):
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def cached_query(cache: Path, name: str, fn) -> list[dict]:
    p = cache / f"{name}.csv"
    if p.is_file():
        csv.field_size_limit(1 << 24)
        with open(p, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    rows = fn()
    cache.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return rows


def choose_solution(cand: dict, sols: list[dict]) -> dict | None:
    """The NSS solution used for the companion frame: the candidate's own solution types first, then any, in the
    order AstroSpectroSB1 > Orbital > OrbitalAlternative."""
    own = set(str(cand["cand_solution_type"]).split(";"))
    usable = [s for s in sols if s["solution_type"] in ORBIT_TYPES and _f(s["period"]) and _f(s["semi_major_axis"])
              and _f(s["parallax"], 0) > 0 and _f(s["inclination"]) is not None and _f(s["eccentricity"], 0) < E_MAX]
    usable.sort(key=lambda s: (s["solution_type"] not in own, ORBIT_TYPES.index(s["solution_type"]), s["solution_id"]))
    return usable[0] if usable else None


def solution_dict(sol: dict, masses: list[dict]) -> dict:
    """The orbit as used by orbit.py (numbers), with M1 from nss_masses (same solution_id first)."""
    d = {k: _f(sol.get(k)) for k in ("period", "period_error", "t_periastron", "t_periastron_error", "eccentricity",
                                    "eccentricity_error", "inclination", "inclination_error", "arg_periastron",
                                    "arg_periastron_error", "pos_ascending_node", "pos_ascending_node_error",
                                    "semi_major_axis", "semi_major_axis_error", "parallax", "parallax_error")}
    for k in ("eccentricity", "arg_periastron"):          # circular solutions: e and omega fixed at 0
        d[k] = d[k] or 0.0
    d.update(solution_type=sol["solution_type"], solution_id=sol["solution_id"], bit_index=int(_f(sol["bit_index"], 0)),
             correlations=sol.get("correlations") or "", center_of_mass_velocity=_f(sol.get("center_of_mass_velocity")))
    if sol["solution_type"] == "AstroSpectroSB1":
        d["k_star"], d["k_star_error"] = _f(sol.get("semi_amplitude_primary")), _f(sol.get("semi_amplitude_primary_error"))
    ms = sorted(masses, key=lambda m: (m["solution_id"] != sol["solution_id"], m["solution_id"]))
    m1 = next((m for m in ms if _f(m["m1"])), None)
    if m1:
        lo, hi = _f(m1["m1_lower"], _f(m1["m1"])), _f(m1["m1_upper"], _f(m1["m1"]))
        d.update(m1=_f(m1["m1"]), m1_error=max((hi - lo) / 2.0, 0.0), m1_source="nss_masses")
    else:
        d.update(m1=M1_DEFAULT, m1_error=M1_DEFAULT_ERR, m1_source="default")
    return d


def match_spectra(cand: dict, eso: dict) -> list[dict]:
    """ESO spectra pointed within MATCH_ARCSEC of the host at J2000.0 or at the observation epoch."""
    ra, de = _f(cand["ra"]), _f(cand["dec"])
    pa, pd = _f(cand["pmra"], 0.0), _f(cand["pmdec"], 0.0)
    cosd = math.cos(math.radians(de))
    lo = np.searchsorted(eso["dec"], de - 0.02)
    hi = np.searchsorted(eso["dec"], de + 0.02)
    out = []
    for i in range(lo, hi):
        ep = 2000.0 + (eso["t"][i] - 51544.5) / 365.25
        ok = False
        for e in (2000.0, ep):
            r = ra + pa * (e - 2017.5) / 3.6e6 / cosd
            d = de + pd * (e - 2017.5) / 3.6e6
            if math.hypot((eso["ra"][i] - r) * cosd, eso["dec"][i] - d) * 3600 < MATCH_ARCSEC:
                ok = True
        if ok:
            out.append(eso["rows"][i])
    return out


def build(cache: Path, write_plan: bool = True) -> dict:
    cands = cached_query(cache, "gaia_candidates", lambda: archives.tap_async(CAND_ADQL))
    nss = cached_query(cache, "gaia_nss_two_body_orbit", lambda: archives.tap_async(NSS_ADQL))
    masses = cached_query(cache, "gaia_nss_masses", lambda: archives.tap_async(MASS_ADQL))
    eso_rows = cached_query(cache, "eso_harps_espresso", lambda: archives.tap_sync(ESO_ADQL))
    by_sid = defaultdict(list)
    for s in nss:
        by_sid[s["source_id"]].append(s)
    m_by_sid = defaultdict(list)
    for m in masses:
        m_by_sid[m["source_id"]].append(m)
    eso_rows = sorted(eso_rows, key=lambda r: (float(r["s_dec"]), r["dp_id"]))
    eso = {"rows": eso_rows, "ra": np.array([float(r["s_ra"]) for r in eso_rows]),
           "dec": np.array([float(r["s_dec"]) for r in eso_rows]),
           "t": np.array([float(r["t_min"]) for r in eso_rows])}

    targets, shards, done = [], [], set()
    for c in sorted(cands, key=lambda r: (int(r["source_id"]), r["gaia_candidate_id"])):
        sid = c["source_id"]
        row = {k: c[k] for k in ("source_id", "gaia_candidate_id", "gaia_confirmed_id", "known_system", "origin",
                                 "cand_solution_type", "comments", "ra", "dec", "ecl_lat", "ecl_lon",
                                 "phot_g_mean_mag", "bp_rp", "parallax", "ruwe", "unreliable_astrometry",
                                 "radial_velocity", "teff")}
        b = _f(c["ecl_lat"])
        row["in_etz"] = None if b is None else abs(b) < ETZ_HALF_WIDTH
        sol = choose_solution(c, by_sid.get(sid, []))
        excluded = str(c["comments"]).strip().upper() in EXCLUDED_COMMENTS or c["unreliable_astrometry"] == "true"
        row.update(orbit_solution_type="", orbit_solution_id="", period_d="", eccentricity="", inclination_deg="",
                   inclination_error_deg="", pos_ascending_node_deg="", m1_msun="", m2_msun="", k_comp_kms="",
                   n_harps=0, n_espresso=0, n_usable=0, n_shards=0, coadd=False, excluded=excluded,
                   radio_coverage="not checked")
        spectra = match_spectra(c, eso) if c["ra"] else []
        row["n_harps"] = sum(s["instrument_name"] == "HARPS" for s in spectra)
        row["n_espresso"] = sum(s["instrument_name"] == "ESPRESSO" for s in spectra)
        if sol is not None:
            od = solution_dict(sol, m_by_sid.get(sid, []))
            row.update(orbit_solution_type=od["solution_type"], orbit_solution_id=od["solution_id"],
                       period_d=od["period"], eccentricity=od["eccentricity"], inclination_deg=od["inclination"],
                       inclination_error_deg=od["inclination_error"], pos_ascending_node_deg=od["pos_ascending_node"],
                       m1_msun=od["m1"])
            tm = np.array([float(s["t_min"]) + float(s["t_exptime"] or 0) / 172800.0 + 2400000.5 for s in spectra])
            pred = orbit.predict(od, orbit.bjd_to_tdays(tm) if len(tm) else np.zeros(1), seed=orbit.seed_of(sid))
            row.update(m2_msun=pred["m2_msun"], k_comp_kms=pred["k_comp_kms"])
            if spectra and not excluded and sid not in done:   # a source listed twice is co-added once
                done.add(sid)
                ok = [s for s, sv in zip(spectra, pred["sigma_v_comp"])
                      if sv <= SIGMA_V_MAX and _f(s["snr"], 0) >= SNR_MIN]
                row["n_usable"] = len(ok)
                if len(ok) >= HOST_MIN:
                    vc = {s["dp_id"]: v for s, v in zip(spectra, pred["v_comp"])}
                    blocks = [b for b in make_blocks(sid, ok)
                              if float(np.std([vc[s["dp_id"]] for s in b[3]])) >= V_RMS_MIN]
                    for key, ins, group, members in blocks:
                        shards.append({"key": key, "size_mb": round(MB_PER_SPECTRUM[ins] * len(members), 1),
                                       "spec": shard_spec(c, od, ins, group, members)})
                    row["n_shards"] = len(blocks)
                    row["coadd"] = bool(blocks)
        targets.append(row)

    cols = list(targets[0].keys())
    with open(HERE / "targets.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in targets:
            w.writerow({k: ("true" if v is True else "false" if v is False else
                            format(v, ".6g") if isinstance(v, float) else v) for k, v in r.items()})
    shards.sort(key=lambda s: s["key"])
    (HERE / "shard_specs.json").write_text(json.dumps(shards, indent=0, separators=(",", ":")) + "\n",
                                           encoding="utf-8")
    if write_plan and (HERE / "plan.json").is_file():
        plan = json.loads((HERE / "plan.json").read_text(encoding="utf-8"))
        plan["search"]["shards"] = shards
        (HERE / "plan.json").write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8")
    summary = {"candidates": len(targets), "with_orbit": sum(bool(r["orbit_solution_type"]) for r in targets),
               "excluded_comments_or_astrometry": sum(r["excluded"] for r in targets),
               "with_any_eso_spectrum": sum((r["n_harps"] + r["n_espresso"]) > 0 for r in targets),
               "hosts_coadded": sum(r["coadd"] for r in targets), "shards": len(shards),
               "spectra": sum(len(s["spec"]["spectra"]) for s in shards),
               "download_gb": round(sum(s["size_mb"] for s in shards) / 1000, 2)}
    print(json.dumps(summary))
    return summary


def make_blocks(sid: str, spectra: list[dict]) -> list[tuple[str, str, str, list[dict]]]:
    """Split a host's usable spectra into shards: one instrument epoch per shard (HARPS before/after the 2015 fibre
    upgrade, ESPRESSO), time-ordered, at most BLOCK_MAX and at least BLOCK_MIN spectra each."""
    groups = defaultdict(list)
    for s in spectra:
        ins = s["instrument_name"]
        g = ("HARPS03" if float(s["t_min"]) < HARPS_FIBRE_MJD else "HARPS15") if ins == "HARPS" else "ESPRESSO"
        groups[(ins, g)].append(s)
    out = []
    for (ins, g), ss in sorted(groups.items()):
        ss.sort(key=lambda s: (float(s["t_min"]), s["dp_id"]))
        if len(ss) < BLOCK_MIN:
            continue
        nb = math.ceil(len(ss) / BLOCK_MAX)
        edges = np.linspace(0, len(ss), nb + 1).round().astype(int)
        for k in range(nb):
            out.append((f"h{sid}-{g}-b{k + 1}", ins, g, ss[edges[k]:edges[k + 1]]))
    return out


def shard_spec(c: dict, od: dict, ins: str, group: str, members: list[dict]) -> dict:
    return {"source_id": c["source_id"], "gaia_candidate_id": c["gaia_candidate_id"],
            "known_system": c["known_system"], "ra": _f(c["ra"]), "dec": _f(c["dec"]),
            "parallax": _f(c["parallax"]), "phot_g_mean_mag": _f(c["phot_g_mean_mag"]), "bp_rp": _f(c["bp_rp"]),
            "teff": _f(c["teff"]), "radial_velocity": _f(c["radial_velocity"]),
            "instrument": ins, "group": group, "orbit": od,
            "spectra": [s["dp_id"] for s in members]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cache", default=str(HERE / "cache" / "catalog"))
    ap.add_argument("--no-plan", action="store_true", help="do not rewrite plan.json's shard list")
    a = ap.parse_args(argv)
    build(Path(a.cache), write_plan=not a.no_plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
