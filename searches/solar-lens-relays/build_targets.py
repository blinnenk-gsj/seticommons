"""Build the frozen star list and the shard list (targets.json) for the solar-lens relay search.

Run once by the maintainers before the search is pre-registered; the output is committed and every shard reads
its stars from it, so shards never query a star catalogue.

Sample: every star and brown dwarf with parallax >= 200 mas (within 5 pc) in
  (1) the 10-parsec sample of Reyle et al. 2021 (A&A 650, A201; VizieR J/A+A/650/A201, table A1), planets excluded;
  (2) Gaia DR4 gaia_source with parallax > 200 and unreliable_astrometry = 'false' (reported count: see targets.json).
Astrometry: Gaia DR4 where the object has a reliable DR4 solution (matched by source_id, which DR4 kept from
EDR3, or by position within 3 arcsec at 2016.0); otherwise the values Reyle et al. adopted (Hipparcos or the
literature for stars too bright for Gaia, e.g. alpha Cen A/B, Sirius A, Procyon A). Components that lack their own
proper motion (unresolved companions listed "FROM:<primary>") take the primary's astrometry and are merged with it.

Shard = one system, or one well-separated part of a system: components within GROUP_ARCMIN of each other at 2016.0
share a shard (their relay boxes overlap); a system spread wider (alpha Cen AB and Proxima) gives several shards.

    python build_targets.py            # writes targets.json and prints the shard list
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import archives   # noqa: E402
import relaytrack as rt   # noqa: E402

PLX_MIN = 200.0          # mas
GROUP_ARCMIN = 10.0      # components closer than this share a shard
MERGE_ARCSEC = 1.0       # components closer than this (or without own astrometry) are one track
REF_YEAR = 2016.0


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def slug(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")
    return s[:28]


def fetch_reyle():
    rows = archives.vizier_table("J/A+A/650/A201/tablea1", columns=["Seq", "Sys", "Name", "ObjType", "ObjName",
                                 "RAICRS", "DEICRS", "Epoch", "plx", "e_plx", "r_plx", "pmRA", "pmDE", "RV",
                                 "SpType", "GaiaEDR3", "HIP", "GJ"])
    return rows


GAIA_ADQL = ("SELECT source_id, ra, dec, ref_epoch, parallax, parallax_error, pmra, pmdec, radial_velocity, "
             "phot_g_mean_mag, ruwe FROM gaiadr4.gaia_source WHERE parallax > 200 "
             "AND unreliable_astrometry = 'false' ORDER BY source_id")


def main() -> int:
    reyle = fetch_reyle()
    gaia = archives.gaia_tap(GAIA_ADQL)
    gaia_by_id = {int(g["source_id"]): g for g in gaia}
    objs = []
    for r in reyle:
        plx = _f(r["plx"])
        if r["ObjType"].strip() == "Planet" or plx is None or plx < PLX_MIN:
            continue
        objs.append(r)
    # attach Gaia DR4
    used = set()
    comps = []
    for r in objs:
        sid = int(r["GaiaEDR3"]) if r["GaiaEDR3"].strip().isdigit() else None
        g = gaia_by_id.get(sid) if sid else None
        own_pm = _f(r["pmRA"]) is not None and not r["r_plx"].startswith("FROM:")
        if g is None and own_pm:   # positional match for objects whose id changed
            s0 = rt.Star(_f(r["RAICRS"]), _f(r["DEICRS"]), _f(r["Epoch"]), _f(r["plx"]), _f(r["pmRA"]),
                         _f(r["pmDE"]), 0.0)
            u = s0.direction(2017.5)
            for gg in gaia:
                if int(gg["source_id"]) in used:
                    continue
                if np.degrees(np.arccos(min(1.0, float(u @ rt.radec_to_vec(_f(gg["ra"]), _f(gg["dec"])))))) * 3600 < 3.0:
                    g = gg
                    break
        c = {"name": r["ObjName"].strip(), "system": r["Name"].strip(), "sys": int(r["Sys"]), "type": r["ObjType"].strip(),
             "sptype": r["SpType"].strip(), "hip": r["HIP"].strip(), "gj": r["GJ"].strip()}
        if g is not None:
            used.add(int(g["source_id"]))
            c.update(ra=_f(g["ra"]), dec=_f(g["dec"]), epoch=_f(g["ref_epoch"]), plx=_f(g["parallax"]),
                     pmra=_f(g["pmra"]), pmdec=_f(g["pmdec"]), rv=_f(g["radial_velocity"]) or _f(r["RV"]) or 0.0,
                     astrometry=f"Gaia DR4 {int(g['source_id'])}", gaia_dr4=int(g["source_id"]))
        elif own_pm:
            c.update(ra=_f(r["RAICRS"]), dec=_f(r["DEICRS"]), epoch=_f(r["Epoch"]), plx=_f(r["plx"]),
                     pmra=_f(r["pmRA"]), pmdec=_f(r["pmDE"]), rv=_f(r["RV"]) or 0.0,
                     astrometry=f"Reyle+2021 ({r['r_plx'].strip()})")
        else:
            c["astrometry"] = f"merged with its primary ({r['r_plx'].strip()})"
        comps.append(c)
    # Gaia DR4 objects within 5 pc that are not in the 10-pc sample
    for g in gaia:
        if int(g["source_id"]) not in used:
            comps.append({"name": f"Gaia DR4 {g['source_id']}", "system": f"Gaia DR4 {g['source_id']}",
                          "sys": 1000 + len(comps), "type": "gaia-only", "sptype": "", "hip": "", "gj": "",
                          "ra": _f(g["ra"]), "dec": _f(g["dec"]), "epoch": _f(g["ref_epoch"]),
                          "plx": _f(g["parallax"]), "pmra": _f(g["pmra"]), "pmdec": _f(g["pmdec"]),
                          "rv": _f(g["radial_velocity"]) or 0.0, "astrometry": f"Gaia DR4 {g['source_id']} (not in Reyle+2021)",
                          "gaia_dr4": int(g["source_id"])})
    # group per system
    systems = {}
    for c in comps:
        systems.setdefault(c["sys"], []).append(c)
    shards = []
    for sysno in sorted(systems):
        members = systems[sysno]
        with_astro = [c for c in members if "ra" in c]
        tracks = []
        for c in with_astro:   # merge components closer than MERGE_ARCSEC
            u = rt.Star.from_dict(c).direction(REF_YEAR)
            for t in tracks:
                if np.degrees(np.arccos(min(1.0, float(u @ t["u"])))) * 3600 < MERGE_ARCSEC:
                    t["also"].append(c["name"])
                    break
            else:
                tracks.append({"u": u, "comp": c, "also": []})
        for c in members:
            if "ra" not in c:
                tracks[0]["also"].append(c["name"])
        # cluster tracks by GROUP_ARCMIN
        groups = []
        for t in tracks:
            for gr in groups:
                if any(np.degrees(np.arccos(min(1.0, float(t["u"] @ o["u"])))) * 60 < GROUP_ARCMIN for o in gr):
                    gr.append(t)
                    break
            else:
                groups.append([t])
        for gi, gr in enumerate(groups):
            first = gr[0]["comp"]
            base = slug(first["system"] if len(groups) == 1 else first["name"])
            key = f"s{sysno:02d}-{base}" if sysno < 1000 else f"g-{first['gaia_dr4']}"
            comp_list = []
            for t in gr:
                c = dict(t["comp"])
                c["also"] = t["also"]
                comp_list.append({k: c[k] for k in ("name", "type", "sptype", "ra", "dec", "epoch", "plx", "pmra",
                                                     "pmdec", "rv", "astrometry", "also", "hip", "gj")})
            shards.append({"key": key[:40], "spec": {"system": first["system"], "components": comp_list}})
    keys = [s["key"] for s in shards]
    assert len(set(keys)) == len(keys), "duplicate shard keys"
    out = {"built": "build_targets.py", "plx_min_mas": PLX_MIN, "group_arcmin": GROUP_ARCMIN,
           "n_reyle_objects": len(objs), "n_gaia_dr4_reliable": len(gaia),
           "n_gaia_dr4_not_in_reyle": sum(1 for c in comps if c["type"] == "gaia-only"),
           "sources": ["Reyle et al. 2021, A&A 650, A201 (VizieR J/A+A/650/A201)",
                       "Gaia DR4 gaia_source (ESA Gaia archive TAP), unreliable_astrometry = 'false'"],
           "shards": shards}
    (HERE / "targets.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    for s in shards:
        cs = s["spec"]["components"]
        print(f"{s['key']:40s} {len(cs)} track(s): " + "; ".join(
            f"{c['name']} ({c['astrometry'][:22]}{', +' + ','.join(c['also']) if c['also'] else ''})" for c in cs))
    print(f"{len(shards)} shards, {sum(len(s['spec']['components']) for s in shards)} tracks; "
          f"{len(objs)} Reyle objects, {len(gaia)} Gaia DR4 reliable, {out['n_gaia_dr4_not_in_reyle']} Gaia-only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
