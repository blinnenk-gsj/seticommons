"""Inputs of one shard of the infrared waste-heat census: the five TAP queries, and saving / loading them.

fetch_shard(key) returns a dict of five tables (lists of dicts of strings, as the archives return them, sorted
into a fixed order), so a live run and an offline rerun from saved inputs score exactly the same rows:

    sample     Gaia DR4 stars of the pixel within 300 pc (search.SAMPLE_COLUMNS)
    neighbours Gaia DR3 sources (IRSA copy) within 12 arcsec of a sample star at epoch 2016.0, at most 4 mag
               fainter in G (the star itself is among them and is removed when scoring)
    allwise    AllWISE sources within 3 arcsec of each sample star at the AllWISE epoch
    tmass      2MASS PSC sources near each sample star at the 2MASS epoch
    density    AllWISE source counts per quarter magnitude in W3 and W4 (SNR >= 5) in a 1-degree cone
"""
from __future__ import annotations

import csv
import gzip
import math
import time
from pathlib import Path

import irdata

PLX_MIN = 3.3333            # mas: 300 pc
POE_MIN = 10.0              # parallax_over_error
NEIGH_RADIUS = 12.0         # arcsec: W4 beam FWHM
NEIGH_DMAG = 4.0            # neighbours at most this much fainter in G than the star
WISE_RADIUS = 3.0           # arcsec: AllWISE match radius at the AllWISE epoch
TMASS_RADIUS = 2.0          # arcsec, plus 2.5 yr of proper motion (2MASS epochs span 1997-2001)
TMASS_RADIUS_MAX = 20.0
DENSITY_RADIUS = 1.0        # deg: cone for the chance-alignment budget

SAMPLE_COLUMNS = ["source_id", "ra", "dec", "l", "b", "pmra", "pmdec", "parallax", "parallax_error",
                  "phot_g_mean_mag", "phot_bp_mean_mag", "phot_rp_mean_mag", "bp_rp", "ruwe", "ipd_frac_multi_peak",
                  "phot_variable_best_class", "teff", "ebpminrp"]
NEIGH_COLUMNS = ["sid", "nid", "g_n", "ra_n", "dec_n"]
ALLWISE_COLUMNS = ["sid", "cntr", "designation", "ra", "dec", "w1mpro", "w1sigmpro", "w1snr", "w1rchi2", "w2mpro",
                   "w2sigmpro", "w2snr", "w2rchi2", "w3mpro", "w3sigmpro", "w3snr", "w3rchi2", "w4mpro", "w4sigmpro",
                   "w4snr", "w4rchi2", "nb", "na", "w1sat", "w2sat", "w3sat", "w4sat", "cc_flags", "ext_flg",
                   "ph_qual", "moon_lev", "w3sigsk", "w4sigsk", "w3nm", "w3m", "w4nm", "w4m", "w3mjdmean"]
TMASS_COLUMNS = ["sid", "cntr", "ra", "dec", "j_m", "j_msigcom", "h_m", "h_msigcom", "k_m", "k_msigcom", "ph_qual",
                 "rd_flg", "bl_flg", "cc_flg", "gal_contam", "mp_flg", "jdate"]
DENSITY_COLUMNS = ["band", "m4", "n", "ra0", "dec0", "radius"]
TABLES = {"sample": SAMPLE_COLUMNS, "neighbours": NEIGH_COLUMNS, "allwise": ALLWISE_COLUMNS,
          "tmass": TMASS_COLUMNS, "density": DENSITY_COLUMNS}


def _cuts(a: str, spec: dict) -> str:
    return (f"{a}.source_id BETWEEN {spec['source_id_min']} AND {spec['source_id_max']} "
            f"AND {a}.parallax > {PLX_MIN} AND {a}.parallax_over_error > {POE_MIN} "
            f"AND {a}.unreliable_astrometry = 'false'")


def sample_adql(spec: dict) -> str:
    cols = ", ".join(f"g.{c}" for c in SAMPLE_COLUMNS)
    return f"SELECT {cols} FROM gaiadr4.gaia_source AS g WHERE {_cuts('g', spec)} ORDER BY g.source_id"


def neighbour_adql() -> str:
    return ("SELECT u.sid, n.source_id AS nid, n.phot_g_mean_mag AS g_n, n.ra AS ra_n, n.dec AS dec_n "
            "FROM TAP_UPLOAD.t AS u, gaia_dr3_source AS n "
            "WHERE CONTAINS(POINT('ICRS', n.ra, n.dec), "
            f"CIRCLE('ICRS', u.ra, u.dec, {NEIGH_RADIUS / 3600.0:.10f})) = 1 "
            f"AND n.phot_g_mean_mag <= u.g + {NEIGH_DMAG}")


def allwise_adql() -> str:
    cols = ", ".join(f"a.{c}" for c in ALLWISE_COLUMNS[1:])
    return (f"SELECT u.sid, {cols} FROM TAP_UPLOAD.t AS u, allwise_p3as_psd AS a "
            "WHERE CONTAINS(POINT('ICRS', a.ra, a.dec), "
            f"CIRCLE('ICRS', u.ra, u.dec, {WISE_RADIUS / 3600.0:.10f})) = 1")


def tmass_adql() -> str:
    cols = ", ".join(f"m.{c}" for c in TMASS_COLUMNS[1:])
    return (f"SELECT u.sid, {cols} FROM TAP_UPLOAD.t AS u, fp_psc AS m "
            "WHERE CONTAINS(POINT('ICRS', m.ra, m.dec), CIRCLE('ICRS', u.ra, u.dec, u.r)) = 1")


def density_adql(band: str, ra0: float, dec0: float) -> str:
    return (f"SELECT FLOOR({band}mpro * 4) AS m4, COUNT(*) AS n FROM allwise_p3as_psd "
            f"WHERE CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra0:.4f}, {dec0:.4f}, {DENSITY_RADIUS})) = 1 "
            f"AND {band}snr >= 5 GROUP BY FLOOR({band}mpro * 4)")


def _pos_at(s: dict, epoch: float) -> tuple[float, float]:
    return irdata.propagate(float(s["ra"]), float(s["dec"]), float(s["pmra"] or 0), float(s["pmdec"] or 0),
                            epoch - irdata.EPOCH_GAIA)


def _sorted(rows: list[dict], cols: list[str], keys: tuple) -> list[dict]:
    out = [{c: ("" if r.get(c) is None else str(r.get(c)).strip()) for c in cols} for r in rows]
    return sorted(out, key=lambda r: tuple(_num(r[k]) for k in keys))


def _num(v: str):
    try:
        return (0, float(v), "")
    except ValueError:
        return (1, 0.0, v)


def fetch_shard(key: str) -> tuple[dict, dict]:
    """Live inputs of one shard and a timing / volume record."""
    spec = irdata.parse_key(key)
    irdata.Counter.reset()
    info, t = {}, time.time()
    sample = irdata.gaia_async(sample_adql(spec))
    info["gaia_sample_s"] = round(time.time() - t, 1)
    up_w, up_t, up_n = [], [], []
    for s in sample:
        ra, dec = _pos_at(s, irdata.EPOCH_DR3)
        up_n.append({"sid": int(s["source_id"]), "ra": ra, "dec": dec, "g": float(s["phot_g_mean_mag"] or 99)})
        ra, dec = _pos_at(s, irdata.EPOCH_ALLWISE)
        up_w.append({"sid": int(s["source_id"]), "ra": ra, "dec": dec})
        ra, dec = _pos_at(s, irdata.EPOCH_2MASS)
        pm = math.hypot(float(s["pmra"] or 0), float(s["pmdec"] or 0)) / 1000.0
        up_t.append({"sid": int(s["source_id"]), "ra": ra, "dec": dec,
                     "r": min(TMASS_RADIUS + 2.5 * pm, TMASS_RADIUS_MAX) / 3600.0})
    t = time.time()
    allwise = irdata.irsa_sync(allwise_adql(), up_w, [("sid", "long"), ("ra", "double"), ("dec", "double")]) if sample else []
    info["irsa_allwise_s"] = round(time.time() - t, 1)
    t = time.time()
    tmass = irdata.irsa_sync(tmass_adql(), up_t, [("sid", "long"), ("ra", "double"), ("dec", "double"),
                                                   ("r", "double")]) if sample else []
    info["irsa_2mass_s"] = round(time.time() - t, 1)
    t = time.time()
    neigh = irdata.irsa_sync(neighbour_adql(), up_n, [("sid", "long"), ("ra", "double"), ("dec", "double"),
                                                      ("g", "double")]) if sample else []
    info["irsa_neighbours_s"] = round(time.time() - t, 1)
    t = time.time()
    density = []
    if sample:
        ra0, dec0, _ = irdata.centre(sample)
        ra0, dec0 = round(ra0, 4), round(dec0, 4)
        for band in ("w3", "w4"):
            for r in irdata.irsa_sync(density_adql(band, ra0, dec0)):
                density.append({"band": band, "m4": r["m4"], "n": r["n"], "ra0": f"{ra0:.4f}", "dec0": f"{dec0:.4f}",
                                "radius": str(DENSITY_RADIUS)})
    info["irsa_density_s"] = round(time.time() - t, 1)
    info.update(bytes=irdata.Counter.nbytes, requests=irdata.Counter.ncalls)
    tables = {"sample": _sorted(sample, SAMPLE_COLUMNS, ("source_id",)),
              "neighbours": _sorted(neigh, NEIGH_COLUMNS, ("sid", "nid")),
              "allwise": _sorted(allwise, ALLWISE_COLUMNS, ("sid", "cntr")),
              "tmass": _sorted(tmass, TMASS_COLUMNS, ("sid", "cntr")),
              "density": _sorted(density, DENSITY_COLUMNS, ("band", "m4"))}
    info["rows"] = {k: len(v) for k, v in tables.items()}
    return tables, info


def save_inputs(folder, key: str, tables: dict) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, cols in TABLES.items():
        with gzip.open(folder / f"{key}.{name}.csv.gz", "wt", newline="", encoding="utf-8", compresslevel=9) as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(tables[name])


def load_inputs(folder, key: str) -> dict:
    out = {}
    for name, cols in TABLES.items():
        p = Path(folder) / f"{key}.{name}.csv.gz"
        with gzip.open(p, "rt", newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        out[name] = _sorted(rows, cols, {"sample": ("source_id",), "neighbours": ("sid", "nid"),
                                         "allwise": ("sid", "cntr"), "tmass": ("sid", "cntr"),
                                         "density": ("band", "m4")}[name])
    return out


def have_inputs(folder, key: str) -> bool:
    return all((Path(folder) / f"{key}.{n}.csv.gz").exists() for n in TABLES)
