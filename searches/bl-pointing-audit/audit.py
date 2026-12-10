"""Audit of the pointing positions recorded in the Breakthrough Listen (BL) open-data archive.

For every ON pointing of a named star, compare the position the archive records (API ``ra``/``decl``; for GBT and Parkes HDF5
these match the file headers, for APF they do not) with where the star actually was at the observation epoch, and express the offset in units of
the primary-beam FWHM of that telescope and band.

Stages (each caches its result under cache/ so that later stages run offline):

    python audit.py enumerate   # every file record of the archive, via time-window queries (metadata only)
    python audit.py resolve     # target names -> SIMBAD identifiers -> Gaia DR4 astrometry (SIMBAD fallback)
    python audit.py analyse     # pointings, offsets, flags, patterns -> results/
    python audit.py all

Data sources (all public, read-only, User-Agent "SETICommons-kit", nothing about the caller is sent):

* BL open-data API  http://seti.berkeley.edu/opendata/api/query-files  -- the ``target`` parameter is matched as a
  case-insensitive prefix, so ``target=`` (empty) matches every file; ``time-start``/``time-end`` (MJD) restrict the
  answer, which is capped at 10,000 rows. The archive is listed by MJD windows, halved whenever an answer is full.
  ``list-targets`` gives every target name (used as a completeness check).
* SIMBAD TAP (CDS, or the CfA mirror when CDS is unavailable): identifier -> object, ICRS J2000 position, proper
  motion, parallax, radial velocity, Gaia DR3 identifier.
* Gaia DR4 (ESA archive TAP): gaiadr4.dr3_neighbourhood (DR3 -> DR4 identifiers) joined to gaiadr4.gaia_source.

No spectra or data files are downloaded. Dependencies: Python standard library only.
"""
from __future__ import annotations

import argparse
import collections
import csv
import gzip
import io
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
RESULTS = HERE / "results"
PRICE = HERE.parent / "bl-bycatch-eirp-limits" / "published" / "price2020_cadences.csv"

USER_AGENT = "SETICommons-kit"
API = "http://seti.berkeley.edu/opendata/api/"
SIMBAD_TAPS = ("https://simbad.cds.unistra.fr/simbad/sim-tap/sync",
               "https://simbad.cfa.harvard.edu/simbad/sim-tap/sync")
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap/sync"
CAP = 10000                 # rows per API answer
THREADS = 4                 # at most 4 concurrent requests to any archive
PAUSE = 0.5                 # seconds between requests of one thread
KEEP = ("id", "target", "ra", "decl", "mjd", "telescope", "center_freq", "file_type", "url", "size")

STATS = collections.Counter()
_lock = threading.Lock()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def http(url: str, data: bytes | None = None, timeout: float = 600, retries: int = 6) -> bytes:
    """GET (or POST when data is given) with retries and exponential backoff."""
    for attempt in range(retries + 1):
        time.sleep(PAUSE)
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT,
                                                                  "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                gz = (r.headers.get("Content-Encoding") or "").lower() == "gzip"
            with _lock:
                STATS["requests"] += 1
                STATS["bytes"] += len(b)        # bytes on the wire
            return gzip.decompress(b) if gz else b
        except urllib.error.HTTPError as e:
            if e.code in (408, 429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(300, 5 * 2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt < retries:
                time.sleep(min(300, 5 * 2 ** attempt))
                continue
            raise
    raise AssertionError("unreachable")


# ============================================================ 1. enumerate the archive

def query_window(lo: float, hi: float, target: str = "") -> list[dict]:
    q = {"target": target, "time-start": f"{lo:.6f}", "time-end": f"{hi:.6f}"}
    b = http(API + "query-files?" + urllib.parse.urlencode(q))
    d = json.loads(b)
    if d.get("result") != "success" and d.get("data") is None:
        raise RuntimeError(f"API error for {q}: {str(d)[:200]}")
    return [{k: r.get(k) for k in KEEP} for r in (d.get("data") or [])]


def enumerate_archive() -> None:
    wdir = CACHE / "windows"
    wdir.mkdir(parents=True, exist_ok=True)

    def run(win):
        lo, hi = win
        f = wdir / f"{lo:.6f}_{hi:.6f}.json.gz"
        if f.exists():
            rows = json.loads(gzip.decompress(f.read_bytes()))
        else:
            rows = query_window(lo, hi)
            f.write_bytes(gzip.compress(json.dumps(rows).encode()))
        return win, rows

    edges = [50000.0 + 64 * i for i in range(int((61600 - 50000) / 64) + 2)]
    todo = [(0.0, 50000.0)] + list(zip(edges[:-1], edges[1:])) + [(edges[-1], 100000.0)]
    allrows, done = {}, []
    while todo:
        batch, todo = todo, []
        with ThreadPoolExecutor(max_workers=THREADS) as ex:
            for (lo, hi), rows in ex.map(run, batch):
                if len(rows) >= CAP:
                    mid = 0.5 * (lo + hi)
                    todo += [(lo, mid), (mid, hi)]
                    log(f"window {lo:.4f}-{hi:.4f}: full ({len(rows)}), splitting")
                    continue
                done.append((lo, hi, len(rows)))
                for r in rows:
                    allrows[r["id"]] = r
        log(f"{len(done)} windows complete, {len(allrows)} files so far, {len(todo)} windows to go, "
            f"{STATS['bytes'] / 1e6:.0f} MB downloaded")
    # completeness check: every target name of list-targets should appear; names that do not are queried by name
    targets = json.loads(http(API + "list-targets"))
    seen = {(r["target"] or "").upper() for r in allrows.values()}
    missing = [t for t in targets if t and t.upper() not in seen]
    log(f"{len(targets)} names in list-targets; {len(missing)} without a file in the windows; querying them by name")
    extra = 0
    for t in missing:
        for r in query_window(0.0, 1e9, t):
            if r["id"] not in allrows:
                allrows[r["id"]] = r
                extra += 1
    log(f"{extra} further files from by-name queries (files with an MJD outside the windows or none)")
    rows = sorted(allrows.values(), key=lambda r: r["id"])
    (CACHE / "files.json.gz").write_bytes(gzip.compress(json.dumps(rows).encode()))
    meta = {"n_files": len(rows), "n_windows": len(done), "missing_names": missing, "extra_by_name": extra,
            "api_requests": STATS["requests"], "api_bytes": STATS["bytes"], "date": time.strftime("%Y-%m-%d")}
    (CACHE / "files_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    log(f"{len(rows)} file records saved")


def load_files() -> list[dict]:
    return json.loads(gzip.decompress((CACHE / "files.json.gz").read_bytes()))



# ============================================================ 2. pointings

# OFF (reference) positions: GBT "_OFF", Parkes "_R" (reference; the Parkes source scan is "_S"), Parkes multibeam
# off-axis beams "_B2".."_B13" (named per beam). "_S" (and the central beam "_B1") is an ON scan whose target name
# is the part before the suffix.
OFF_RE = re.compile(r"(_OFF[A-Z0-9]*|_R|_B([2-9]|1[0-3])|OFF\d*)$", re.I)
ON_SUFFIX_RE = re.compile(r"(_S|_B1)$", re.I)
MIN = 1.0 / 1440.0


def is_off(name: str) -> bool:
    return bool(OFF_RE.search(name or ""))


def base_name(name: str) -> str:
    """Star name of an ON scan: the target name without the Parkes source suffix "_S"."""
    return ON_SUFFIX_RE.sub("", (name or "").strip())


def sep_deg(ra1, de1, ra2, de2) -> float:
    """Angular separation (deg), haversine."""
    r1, d1, r2, d2 = map(math.radians, (ra1, de1, ra2, de2))
    a = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(a))))


def band_of(tel: str, f_mhz: float) -> str:
    if tel == "APF" or not f_mhz:
        return "optical" if tel == "APF" else "?"
    if tel == "GBT":
        for name, lo, hi in (("P", 0, 1000), ("L", 1000, 1950), ("S", 1950, 3200), ("C", 3900, 8100),
                             ("X", 8100, 12500), ("Ku", 12500, 18000), ("K", 18000, 40000)):
            if lo <= f_mhz < hi:
                return name
        return "?"
    if tel == "Parkes":
        if 2000 <= f_mhz < 2600 and abs(f_mhz - 2368) < 50:
            return "UWL"
        return "21cm" if f_mhz < 2000 else "10cm"
    return f"{f_mhz / 1000:.1f}GHz"


def fwhm_arcmin(tel: str, f_mhz: float) -> float | None:
    """Primary-beam FWHM: GBT 12.60'/f[GHz] (GBT Proposer's Guide); Parkes 14.0' x (1382 MHz / f) (multibeam
    central beam at 1.382 GHz, scaled as 1/f). Other telescopes: None."""
    if not f_mhz:
        return None
    if tel == "GBT":
        return 12.60 / (f_mhz / 1000.0)
    if tel == "Parkes":
        return 14.0 * 1382.0 / f_mhz
    return None


def build_pointings(files: list[dict]) -> list[dict]:
    """Group file records into pointings: same telescope and target name, MJDs within one minute of the previous
    file of the group, positions within 1 arcmin of the group's first file."""
    by = collections.defaultdict(list)
    for r in files:
        if r.get("mjd") is None or r.get("ra") is None or r.get("decl") is None:
            continue
        by[(r["telescope"], (r["target"] or "").strip().upper())].append(r)
    out = []
    for (tel, tgt), rs in by.items():
        rs.sort(key=lambda r: r["mjd"])
        groups = []
        for r in rs:
            for g in groups[-3:]:
                if r["mjd"] - g[-1]["mjd"] <= MIN and sep_deg(r["ra"], r["decl"], g[0]["ra"], g[0]["decl"]) < 1 / 60:
                    g.append(r)
                    break
            else:
                groups.append([r])
        for g in groups:
            fr = sorted(x["center_freq"] or 0.0 for x in g)
            fc = fr[len(fr) // 2]
            ras = sorted(x["ra"] for x in g)
            des = sorted(x["decl"] for x in g)
            out.append({"telescope": tel, "target": g[0]["target"], "name": tgt, "mjd": g[0]["mjd"],
                        "mjd_last": g[-1]["mjd"], "n_files": len(g), "center_freq": fc,
                        "band": band_of(tel, fc), "ra": ras[len(ras) // 2], "dec": des[len(des) // 2],
                        "pos_spread_arcsec": 3600 * max(sep_deg(x["ra"], x["decl"], g[0]["ra"], g[0]["decl"]) for x in g),
                        "file_types": "|".join(sorted({x["file_type"] for x in g})),
                        "url": sorted((x["url"] for x in g), key=lambda u: (".h5" not in u, u))[0],
                        "is_off": is_off(tgt), "base": base_name(g[0]["target"]),
                        "no_position": g[0]["ra"] == 0 and g[0]["decl"] == 0})
    out.sort(key=lambda p: (p["telescope"], p["mjd"]))
    return out


# ============================================================ 3. name resolution

def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").upper()


def tap_csv(url: str, adql: str, timeout: float = 600) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}).encode()
    b = http(url, data, timeout)
    text = b.decode("utf-8", "replace")
    if text.lstrip().startswith("<"):
        raise RuntimeError("TAP error document: " + " ".join(re.sub(r"<[^>]+>", " ", text).split())[:300])
    return list(csv.DictReader(io.StringIO(text)))


_simbad = {"url": None}


def simbad(adql: str) -> list[dict]:
    """SIMBAD TAP on CDS, or the CfA mirror when CDS does not answer."""
    urls = [_simbad["url"]] if _simbad["url"] else list(SIMBAD_TAPS)
    err = None
    for u in urls + [x for x in SIMBAD_TAPS if x not in urls]:
        try:
            rows = tap_csv(u, adql)
            _simbad["url"] = u
            return rows
        except Exception as e:      # noqa: BLE001 - try the mirror
            err = e
            log(f"SIMBAD at {u} failed: {str(e)[:120]}")
    raise RuntimeError(f"SIMBAD unavailable: {err}")


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


SIMBAD_COLS = ("b.main_id, b.ra, b.dec, b.pmra, b.pmdec, b.plx_value, b.rvz_radvel, b.otype, b.coo_qual, "
               "b.coo_bibcode, b.oid")


ALIASES = {"ALPHACEN": "* alf Cen A", "PROXCEN": "NAME Proxima Centauri", "PROXIMACEN": "NAME Proxima Centauri",
           "TAUCETI": "* tau Cet", "EPSERI": "* eps Eri", "BARNARD": "NAME Barnard's star", "BARNARDS": "NAME Barnard's star"}


def name_variants(name: str) -> list[str]:
    """Spellings to try in SIMBAD for a BL target name: as recorded (or a hand-entered alias for a few common
    names), then catalogue prefix and number separated, component letter separated, mixed case."""
    v = [ALIASES.get(norm(name), name)]
    s = name.replace("_", " ").strip()
    m = re.match(r"^([A-Za-z]+)[ ]?(\d.*)$", s)
    if m:
        v.append(f"{m.group(1)} {m.group(2)}")
        v.append(f"{m.group(1).capitalize()} {m.group(2)}")
        c = re.match(r"^(\d+)([A-Ca-c])$", m.group(2))
        if c:
            v.append(f"{m.group(1)} {c.group(1)} {c.group(2).upper()}")
    v.append(s)
    v.append(s.title())
    if s.upper().startswith("KEPLER") or s.upper().startswith("ROSS") or s.upper().startswith("WOLF"):
        v.append(s.capitalize())
    m = re.match(r"^KEPLER-?(\d+)([A-Ha-h])?$", name.strip(), re.I)
    if m:                                   # Kepler planet names -> host star
        v.append(f"Kepler-{m.group(1)}")
    m = re.match(r"^(GJ|GL)[ _]?(\d+(?:\.\d+)?)([A-C]{1,2})?$", name.strip(), re.I)
    if m:                                   # GJ multiple systems: primary component
        v.append(f"GJ {m.group(2)} A")
    m = re.match(r"^LP[ _]?(\d+)-0*(\d+)$", name.strip(), re.I)
    if m:
        v.append(f"LP {m.group(1)}-{m.group(2)}")
    v.append(vs_strip(name))
    return list(dict.fromkeys(x for x in v if x))


def vs_strip(name: str) -> str:
    """Last resort: a trailing component letter removed (GJ411A -> GJ 411), flagged in the output."""
    m = re.match(r"^([A-Za-z]+)[ _]?(\d+)[A-Ca-c]$", name.strip())
    return f"{m.group(1)} {m.group(2)}" if m else ""


def resolve_names(names: list[str]) -> dict:
    """name -> SIMBAD row (main_id, ICRS J2000 position, proper motion, parallax, RV, otype, Gaia DR3 id)."""
    out_path = CACHE / "simbad.json"
    res = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    for rnd in range(10):
        todo = {}
        for n in names:
            if n in res:
                continue
            vs = name_variants(n)
            if rnd < len(vs):
                todo[vs[rnd]] = n
        if not todo:
            continue
        keys = list(todo)
        log(f"SIMBAD round {rnd}: {len(keys)} spellings")
        for i in range(0, len(keys), 300):
            spell = keys[i:i + 300]
            adql = (f"SELECT i.id AS matched, {SIMBAD_COLS}, g.id AS gaia_dr3 FROM ident AS i "
                    "JOIN basic AS b ON b.oid = i.oidref "
                    "LEFT OUTER JOIN ident AS g ON g.oidref = i.oidref AND g.id LIKE 'Gaia DR3 %' "
                    f"WHERE i.id IN ({', '.join(q(s) for s in spell)})")
            rows = simbad(adql)
            by = {}
            for r in rows:
                by.setdefault(norm(r["matched"]), r)
            for s in spell:
                r = by.get(norm(s))
                if r and todo[s] not in res:
                    r = dict(r)
                    r["spelling"] = s
                    r["component_stripped"] = s == vs_strip(todo[s])
                    res[todo[s]] = r
        out_path.write_text(json.dumps(res, indent=0, sort_keys=True), encoding="utf-8")
    return res


def gaia_dr4(dr3_ids: list[int]) -> dict:
    """Gaia DR3 source_id -> best Gaia DR4 match (gaiadr4.dr3_neighbourhood, probable match closest in position)."""
    out_path = CACHE / "gaia_dr4.json"
    res = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    todo = [i for i in dict.fromkeys(dr3_ids) if str(i) not in res]
    for k in range(0, len(todo), 400):
        chunk = todo[k:k + 400]
        adql = ("SELECT n.dr3_source_id, n.source_id, n.angular_distance, n.magnitude_difference, n.probable_match, "
                "g.ra, g.dec, g.pmra, g.pmdec, g.parallax, g.radial_velocity, g.ref_epoch, g.phot_g_mean_mag, g.ruwe "
                "FROM gaiadr4.dr3_neighbourhood AS n JOIN gaiadr4.gaia_source AS g ON g.source_id = n.source_id "
                f"WHERE n.dr3_source_id IN ({', '.join(str(i) for i in chunk)})")
        try:
            rows = tap_csv(GAIA_TAP, adql)
        except RuntimeError:    # ruwe may be missing in DR4: retry without it
            rows = tap_csv(GAIA_TAP, adql.replace(", g.ruwe", ""))
        best = {}
        for r in rows:
            key = r["dr3_source_id"]
            rank = (r["probable_match"].lower() != "true", float(r["angular_distance"] or 1e9))
            if key not in best or rank < best[key][0]:
                best[key] = (rank, r)
        for i in chunk:
            res[str(i)] = best[str(i)][1] if str(i) in best else None
        log(f"Gaia DR4: {min(k + 400, len(todo))}/{len(todo)} DR3 ids looked up")
        out_path.write_text(json.dumps(res, indent=0, sort_keys=True), encoding="utf-8")
    return res


NONSTELLAR_STAR_OTYPES = {"Cl*", "C?*", "GlC", "Gl?", "OpC", "As*", "St*", "MGr", "**?"}


STAR_CATALOGUE_RE = re.compile(r"^(HIP|HD|HR|GJ|GL|TYC|LHS|LTT|NLTT|BD[+-]|CD-|LP)[ _-]?\d", re.I)


def is_stellar(otype: str, name: str = "") -> bool:
    """Stellar SIMBAD object type, or a name from a star catalogue (HIP, HD, GJ ...) whatever its otype (e.g. a
    variable-star candidate type such as 'RR?' or 'LP?')."""
    o = (otype or "").strip()
    if STAR_CATALOGUE_RE.match(name or "") and o not in NONSTELLAR_STAR_OTYPES:
        return True
    if o in NONSTELLAR_STAR_OTYPES:
        return False
    return "*" in o or o in ("Pl", "Pl?", "BD?", "LM?", "WD?", "HS?", "PM?", "BS?", "RG?", "s?r", "s?b", "s?y",
                             "No*", "Y*?", "TT?")


def resolve() -> None:
    pts = build_pointings(load_files())
    names = sorted({p["base"] for p in pts if not p["is_off"] and p["base"]})
    log(f"{len(pts)} pointings, {len(names)} distinct ON names to resolve")
    sim = resolve_names(names)
    dr3 = [int(r["gaia_dr3"].split()[-1]) for n, r in sim.items() if r.get("gaia_dr3") and is_stellar(r["otype"], n)]
    gaia_dr4(dr3)
    log(f"{len(sim)} names resolved by SIMBAD; {len(dr3)} with a Gaia DR3 identifier")


# ============================================================ 4. astrometry helpers

def mjd_to_year(mjd: float) -> float:
    return 2000.0 + (mjd - 51544.5) / 365.25


def unit(ra, dec):
    a, d = math.radians(ra), math.radians(dec)
    return (math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d))


def radec(v):
    x, y, z = v
    r = math.sqrt(x * x + y * y + z * z)
    return math.degrees(math.atan2(y, x)) % 360.0, math.degrees(math.asin(z / r))


def propagate(ra, dec, pmra, pmdec, ep0, ep1):
    """Linear space motion on the sphere: position at epoch ep1 from (ra, dec) at ep0 and proper motion (mas/yr,
    pmra including cos dec). Radial velocity and perspective acceleration are ignored (sub-arcsec here)."""
    dt = ep1 - ep0
    a, d = math.radians(ra), math.radians(dec)
    p = (-math.sin(a), math.cos(a), 0.0)
    q_ = (-math.sin(d) * math.cos(a), -math.sin(d) * math.sin(a), math.cos(d))
    r = unit(ra, dec)
    k = math.radians(1.0 / 3.6e6) * dt
    v = tuple(r[i] + k * (pmra * p[i] + pmdec * q_[i]) for i in range(3))
    return radec(v)


def precess(ra, dec, ep1, ep0=2000.0):
    """IAU 1976 precession of a mean position from Julian epoch ep0 (J2000 only) to ep1."""
    assert ep0 == 2000.0
    T = (ep1 - 2000.0) / 100.0
    s = math.radians(1 / 3600)
    zeta = (2306.2181 * T + 0.30188 * T * T + 0.017998 * T ** 3) * s
    z = (2306.2181 * T + 1.09468 * T * T + 0.018203 * T ** 3) * s
    th = (2004.3109 * T - 0.42665 * T * T - 0.041833 * T ** 3) * s
    cz, sz, cZ, sZ, ct, st = math.cos(zeta), math.sin(zeta), math.cos(z), math.sin(z), math.cos(th), math.sin(th)
    P = ((cZ * ct * cz - sZ * sz, -cZ * ct * sz - sZ * cz, -cZ * st),
         (sZ * ct * cz + cZ * sz, -sZ * ct * sz + cZ * cz, -sZ * st),
         (st * cz, -st * sz, ct))
    r = unit(ra, dec)
    return radec(tuple(sum(P[i][j] * r[j] for j in range(3)) for i in range(3)))


def offsets(ra_rec, de_rec, ra_s, de_s):
    """(total, east, north) offset of the recorded position from the star, arcmin."""
    tot = sep_deg(ra_rec, de_rec, ra_s, de_s) * 60
    d_ra = ((ra_rec - ra_s + 180) % 360 - 180) * math.cos(math.radians(de_s)) * 60
    return tot, d_ra, (de_rec - de_s) * 60


def sexa(x: float, hours: bool) -> str:
    v = x / 15.0 if hours else x
    sg = "-" if v < 0 else ("" if hours else "+")
    v = abs(v)
    d = int(v)
    m = int((v - d) * 60)
    sec = (v - d - m / 60) * 3600
    if round(sec, 1) >= 60:
        sec, m = 0.0, m + 1
    if m >= 60:
        m, d = m - 60, d + 1
    return f"{sg}{d:02d}:{m:02d}:{sec:04.1f}"


def digit_diff(a: str, b: str) -> str:
    """Positions where two equal-format sexagesimal strings differ, e.g. 'dd:Mm' style description."""
    if len(a) != len(b):
        return "format"
    labels = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            labels.append(f"{i}:{x}->{y}")
    return " ".join(labels)


# ============================================================ 5. analysis

def star_position(sim: dict, dr4: dict, mjd: float):
    """Star position at the observation epoch and its provenance. Gaia DR4 when the SIMBAD object has a Gaia DR3
    identifier with a DR4 match whose position, moved back to J2000, lies within 5 arcsec of SIMBAD's; else SIMBAD
    (ICRS J2000 with its proper motion)."""
    ep = mjd_to_year(mjd)
    f = lambda v: float(v) if v not in (None, "") else None   # noqa: E731
    s_ra, s_de = f(sim.get("ra")), f(sim.get("dec"))
    s_pa, s_pd = f(sim.get("pmra")) or 0.0, f(sim.get("pmdec")) or 0.0
    g = None
    if sim.get("gaia_dr3"):
        g = dr4.get(sim["gaia_dr3"].split()[-1])
    if g and g.get("ra"):
        g_ra, g_de, g_ep = float(g["ra"]), float(g["dec"]), float(g["ref_epoch"] or 2017.5)
        g_pa, g_pd = f(g.get("pmra")), f(g.get("pmdec"))
        if g_pa is None:      # two-parameter solution: use SIMBAD's proper motion
            g_pa, g_pd = s_pa, s_pd
        if s_ra is None or sep_deg(*propagate(g_ra, g_de, g_pa, g_pd, g_ep, 2000.0), s_ra, s_de) * 3600 < 5:
            return propagate(g_ra, g_de, g_pa, g_pd, g_ep, ep), "gaia_dr4", int(g["source_id"])
    if s_ra is None:
        return None, "none", None
    return propagate(s_ra, s_de, s_pa, s_pd, 2000.0, ep), "simbad", None


def anomaly(ra, dec, ra_s, de_s) -> str:
    """Kind of mismatch between a recorded position and the star."""
    kinds = []
    if ra == 0 and dec == 0:
        kinds.append("zero_position")
    elif abs(ra - round(ra)) < 1e-9 and abs(dec - round(dec)) < 1e-9:
        kinds.append("integer_degree_position")
    elif abs(ra * 10 - round(ra * 10)) < 1e-9 and abs(dec * 10 - round(dec * 10)) < 1e-9:
        kinds.append("rounded_to_0.1deg")
    if abs(((ra * 15 - ra_s + 180) % 360) - 180) < 1.0:
        kinds.append("ra_in_hours")
    if abs(dec + de_s) < 0.1 and abs(de_s) > 0.2:
        kinds.append("dec_sign_flipped")
    tot, de, dn = offsets(ra, dec, ra_s, de_s)
    if tot > 60:
        kinds.append("over_1deg")
    if abs(dn) > 3 * abs(de):
        kinds.append("mainly_dec")
    elif abs(de) > 3 * abs(dn):
        kinds.append("mainly_ra")
    else:
        kinds.append("ra_and_dec")
    return "|".join(kinds)


def dms_parts(x: float) -> tuple[int, int, float]:
    """|x| (deg) as whole degrees, whole minutes, seconds (seconds rounded to 0.1")."""
    a = round(abs(x) * 36000) / 36000
    d = int(a)
    m = int((a - d) * 60 + 1e-9)
    return d, m, round((a - d - m / 60) * 3600, 1)


def decode_packed(v: float) -> float:
    """Decode a SIGPROC-style packed angle ddmmss.s (sign applies to the whole number)."""
    sg = -1.0 if v < 0 else 1.0
    a = abs(v)
    d = int(a // 10000)
    m = int((a - d * 10000) // 100)
    return sg * (d + m / 60 + (a - d * 10000 - m * 100) / 3600)


def predicted_errors(star_dec: float) -> dict:
    """Declinations a negative star declination turns into under the error mechanisms found in this audit.

    A  "sign on degrees only, decimal":   -(d) + m/60 + s/3600, i.e. -d + f
    B  "sign on degrees only, packed":    ddmmss.s packed as -d*10000 + m*100 + s, then decoded correctly
                                          (gives (d-1) deg, (99-m) min, (100-s) s, i.e. -(d + 0.6778 - f))
    F  "sign lost":                        +|dec|
    """
    if star_dec >= 0:
        return {}
    d, m, s = dms_parts(star_dec)
    return {"F_sign_lost": abs(star_dec),
            "A_sign_on_degrees_decimal": -d + m / 60 + s / 3600,
            "B_sign_on_degrees_packed": decode_packed(-d * 10000 + m * 100 + s)}


def error_family(rec_dec: float, star_dec: float, tol_deg: float = 0.5 / 60) -> str:
    """Name of the mechanism that reproduces a recorded declination from the star's declination, if any.
    Mechanisms whose prediction equals the true declination (within tol) are not counted as errors."""
    if abs(rec_dec) > 90:
        return "undecoded_packed_value"
    if abs(rec_dec - star_dec) <= tol_deg:
        return ""
    for k, v in predicted_errors(star_dec).items():
        if abs(v - star_dec) > tol_deg and abs(rec_dec - v) <= tol_deg:
            return k
    return "unexplained"


def load_price() -> list[dict]:
    rows = []
    with open(PRICE, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            h, m, s = (float(x) for x in r["ra_hms"].split(":"))
            dd = r["dec_dms"].strip()
            sg = -1 if dd.startswith("-") else 1
            d, m2, s2 = (float(x) for x in dd.lstrip("+-").split(":"))
            rows.append({**r, "mjd_start": float(r["mjd_start"]), "ra": 15 * (h + m / 60 + s / 3600),
                         "dec": sg * (d + m2 / 60 + s2 / 3600)})
    return rows


def price_match(p: dict, price: dict) -> dict | None:
    """Price et al. 2020 cadence of this pointing: same telescope and target, ON scan within 72 min after the
    cadence start (price: rows indexed by normalised target name)."""
    best = None
    for r in price.get(norm(p["base"]), []):
        if r["telescope"] != p["telescope"]:
            continue
        dt = p["mjd"] - r["mjd_start"]
        if -0.003 <= dt <= 0.05 and (best is None or abs(dt) < abs(p["mjd"] - best["mjd_start"])):
            best = r
    return best


def cone_stars(ra: float, dec: float, radius_deg: float) -> list[dict]:
    """Catalogued stars (SIMBAD, V < 13 or with a HIP/HD/GJ identifier) within radius of a position."""
    adql = (f"SELECT TOP 40 b.main_id, b.ra, b.dec, b.otype, b.pmra, b.pmdec, f.flux AS vmag, "
            f"DISTANCE(POINT('ICRS', b.ra, b.dec), POINT('ICRS', {ra:.6f}, {dec:.6f})) AS d "
            "FROM basic AS b LEFT OUTER JOIN flux AS f ON f.oidref = b.oid AND f.filter = 'V' "
            f"WHERE CONTAINS(POINT('ICRS', b.ra, b.dec), CIRCLE('ICRS', {ra:.6f}, {dec:.6f}, {radius_deg:.5f})) = 1 "
            "AND (f.flux < 11 OR b.main_id LIKE 'HD %' OR b.main_id LIKE 'HIP %' OR b.main_id LIKE 'GJ %') "
            "ORDER BY d")
    return simbad(adql)


def analyse() -> None:
    RESULTS.mkdir(exist_ok=True)
    files = load_files()
    pts = build_pointings(files)
    sim = json.loads((CACHE / "simbad.json").read_text(encoding="utf-8"))
    dr4 = json.loads((CACHE / "gaia_dr4.json").read_text(encoding="utf-8"))
    price = load_price()
    price_idx = collections.defaultdict(list)
    for r in price:
        price_idx[norm(r["target"])].append(r)
    counts = collections.Counter()
    on = []
    for p in pts:
        counts[f"pointings_{p['telescope']}"] += 1
        if p["is_off"]:
            counts["off_pointings"] += 1
            continue
        if p["no_position"]:
            counts["on_no_position_recorded"] += 1
            p["category"] = "no_position"
            continue
        s = sim.get(p["base"])
        if not s:
            counts["on_unresolved"] += 1
            p["category"] = "unresolved"
            continue
        if not is_stellar(s["otype"], p["base"]):
            counts["on_nonstellar"] += 1
            p["category"] = "nonstellar:" + s["otype"]
            continue
        (ra_s, de_s), src, dr4_id = star_position(s, dr4, p["mjd"])
        tot, de, dn = offsets(p["ra"], p["dec"], ra_s, de_s)
        fw = fwhm_arcmin(p["telescope"], p["center_freq"])
        ep = mjd_to_year(p["mjd"])
        # alternative hypotheses for a mismatch: J2000 without proper motion, mean equator of date, B1950-like
        s_ra, s_de = float(s["ra"]), float(s["dec"])
        alt = {"j2000_nopm": sep_deg(p["ra"], p["dec"], s_ra, s_de) * 60,
               "of_date": sep_deg(p["ra"], p["dec"], *precess(s_ra, s_de, ep)) * 60,
               "b1950": sep_deg(p["ra"], p["dec"], *precess(s_ra, s_de, 1950.0)) * 60}
        p.update(category="star", simbad_main_id=s["main_id"], simbad_otype=s["otype"], matched_spelling=s["spelling"],
                 pos_source=src, gaia_dr4_source_id=dr4_id, star_ra=ra_s, star_dec=de_s, offset_arcmin=tot,
                 off_east_arcmin=de, off_north_arcmin=dn, fwhm_arcmin=fw,
                 offset_fwhm=None if fw is None else tot / fw,
                 beam_gain=None if fw is None else math.exp(-4 * math.log(2) * (tot / fw) ** 2),
                 alt_j2000_nopm_arcmin=alt["j2000_nopm"], alt_of_date_arcmin=alt["of_date"],
                 alt_b1950_arcmin=alt["b1950"],
                 rec_ra_sexa=sexa(p["ra"], True), rec_dec_sexa=sexa(p["dec"], False),
                 star_ra_sexa=sexa(ra_s, True), star_dec_sexa=sexa(de_s, False),
                 pmra=s.get("pmra"), pmdec=s.get("pmdec"))
        p["anomaly"] = anomaly(p["ra"], p["dec"], ra_s, de_s) if (fw is None and tot > 1) or (fw is not None and tot > 0.5 * fw) else ""
        # mechanism of a Dec error (RA within max(0.5', FWHM/4) of the star), or an offset that involves RA
        # (catalogues used at the telescopes may hold J2000 positions without proper motion: both are tried)
        de_j = offsets(p["ra"], p["dec"], s_ra, s_de)[1]
        fam = [error_family(p["dec"], x) for x in (de_s, s_de)]
        fam = fam[0] if fam[0] not in ("unexplained",) or fam[1] == "unexplained" else fam[1]
        p["error_family"] = (fam if min(abs(de), abs(de_j)) < max(0.5, 0.25 * (fw or 0)) or abs(p["dec"]) > 90
                             else "unexplained_ra_offset" if tot > 0.5 else "")
        p["ra_digit_diff"] = digit_diff(p["rec_ra_sexa"], p["star_ra_sexa"]) if tot > 1 else ""
        p["dec_digit_diff"] = digit_diff(p["rec_dec_sexa"], p["star_dec_sexa"]) if tot > 1 else ""
        pm = price_match(p, price_idx)
        p["in_price2020"] = pm is not None
        p["price_row"] = None if pm is None else f"{pm['telescope']}|{pm['band']}|{pm['target']}|{pm['mjd_start']:.6f}"
        p["price_offset_arcmin"] = None if pm is None else sep_deg(p["ra"], p["dec"], pm["ra"], pm["dec"]) * 60
        on.append(p)
    # scans recorded with several positions: Parkes multibeam (one record per beam / compute node) and GBT scans
    # whose compute nodes recorded different positions
    scans = collections.defaultdict(list)
    for p in on:
        scans[(p["telescope"], norm(p["base"]), round(p["mjd"] * 1440))].append(p)
    keep = []
    for (tel, _, _), ps in scans.items():
        ps.sort(key=lambda p: p["offset_arcmin"])
        n = len(ps)
        for i, p in enumerate(ps):
            p["n_positions_in_scan"] = n
        if tel == "Parkes" and n >= 5:          # multibeam: keep the beam nearest the star, drop the outer beams
            counts["parkes_multibeam_outer_beam_records_dropped"] += n - 1
            ps[0]["scan_note"] = "parkes_multibeam_nearest_beam"
            keep.append(ps[0])
            continue
        for p in ps:
            if n > 1:
                p["scan_note"] = "positions_differ_between_files_of_scan"
            keep.append(p)
    on = sorted(keep, key=lambda p: (p["telescope"], p["mjd"]))
    counts["on_star_pointings"] = len(on)
    # flags; APF (optical) has no beam: offsets are listed but the beam flags are for radio telescopes only
    for p in on:
        r = p["offset_fwhm"]
        p["flag"] = "" if r is None else (">1FWHM" if r > 1 else ">0.5FWHM" if r > 0.5 else "")
    # other pointings of the same target
    by_name = collections.defaultdict(list)
    for p in on:
        by_name[norm(p["base"])].append(p)
    for p in on:
        if p["flag"]:
            others = [o for o in by_name[norm(p["base"])] if o is not p and o["offset_fwhm"] is not None]
            good = [o for o in others if not o["flag"]]
            p["same_target_other_pointings"] = len(others)
            p["same_target_good_pointings"] = len(good)
            p["same_target_good_bands"] = "|".join(sorted({f"{o['telescope']}:{o['band']}" for o in good}))
            p["same_target_flagged_bands"] = "|".join(sorted({f"{o['telescope']}:{o['band']}:{o['mjd']:.0f}"
                                                              for o in others if o["flag"]}))
    write_outputs(pts, on, counts, price, files)
    (RESULTS / "off_consistency.json").write_text(json.dumps(off_consistency(on, pts), indent=1), encoding="utf-8")


def invert_family(rec_dec: float, fam: str) -> float | None:
    """True declination that a mechanism maps to rec_dec (for checking OFF positions of a cadence)."""
    if fam == "A_sign_on_degrees_decimal":
        d = math.ceil(-rec_dec - 1e-12)
        return -(d + (rec_dec + d)) if d >= 1 else None
    if fam == "B_sign_on_degrees_packed":
        a = -rec_dec
        d = math.ceil(a - 0.677778 - 1e-12)
        return -(d + (d + 0.677778 - a)) if d >= 1 else None
    return None


def off_consistency(on: list[dict], pts: list[dict]) -> dict:
    """For ON pointings with a sign error, the OFF (reference) pointings of the same cadence (name root + _OFF/_R,
    within 1.5 h): their separation from the recorded ON position, from the star, and -- after undoing the same
    mechanism on the OFF's own declination -- from the star. If the OFF positions were derived from the true ON
    position and then recorded through the same faulty conversion, the last separation is the cadence's nominal
    ON-OFF offset (e.g. 0.5 deg), and the raw separation from the recorded ON takes two values (same or different
    whole degree)."""
    import bisect
    offs = collections.defaultdict(list)
    for o in pts:
        if o["is_off"]:
            offs[o["telescope"]].append(o)
    idx = {t: (sorted(v, key=lambda o: o["mjd"]), sorted(o["mjd"] for o in v)) for t, v in offs.items()}
    stats = collections.defaultdict(collections.Counter)
    examples = collections.defaultdict(list)
    for p in on:
        fam = p.get("error_family")
        if fam not in ("A_sign_on_degrees_decimal", "B_sign_on_degrees_packed") or p["telescope"] not in idx:
            continue
        lst, mj = idx[p["telescope"]]
        root = norm(p["base"])
        for o in lst[bisect.bisect_left(mj, p["mjd"] - 1.5 / 24):bisect.bisect_right(mj, p["mjd"] + 1.5 / 24)]:
            if not norm(o["target"]).startswith(root):
                continue
            inv = invert_family(o["dec"], fam)
            s_rec = sep_deg(o["ra"], o["dec"], p["ra"], p["dec"])
            s_star = sep_deg(o["ra"], o["dec"], p["star_ra"], p["star_dec"])
            s_inv = None if inv is None else sep_deg(o["ra"], inv, p["star_ra"], p["star_dec"])
            key = f"{p['telescope']}|{fam}"
            stats[key][f"sep_recordedON_{s_rec:.2f}|sep_star_after_undo_{'none' if s_inv is None else f'{s_inv:.2f}'}"] += 1
            if len(examples[key]) < 5:
                examples[key].append({"on": p["target"], "off": o["target"], "mjd": round(o["mjd"], 5),
                                      "off_dec_recorded": o["dec"], "off_dec_undone": inv, "star_dec": p["star_dec"],
                                      "sep_from_recorded_on_deg": round(s_rec, 4), "sep_from_star_deg": round(s_star, 4),
                                      "sep_from_star_after_undo_deg": None if s_inv is None else round(s_inv, 4)})
    return {"counts": {k: dict(v.most_common(12)) for k, v in stats.items()}, "examples": dict(examples)}


def cadence_context(p: dict, pts: dict) -> list[dict]:
    """Pointings of the same telescope within 1.5 h of a flagged ON pointing (its cadence partners): name, MJD,
    separation from the recorded ON position and from the star."""
    import bisect
    out = []
    tp, mj = pts[p["telescope"]]       # pointings of the telescope sorted by MJD, and their MJDs
    cands = tp[bisect.bisect_left(mj, p["mjd"] - 1.5 / 24):bisect.bisect_right(mj, p["mjd"] + 1.5 / 24)]
    for o in cands:
        if o["telescope"] != p["telescope"] or o is p or abs(o["mjd"] - p["mjd"]) > 1.5 / 24:
            continue
        out.append({"target": o["target"], "mjd": round(o["mjd"], 5), "band": o["band"], "is_off": o["is_off"],
                    "sep_from_recorded_on_deg": round(sep_deg(o["ra"], o["dec"], p["ra"], p["dec"]), 4),
                    "sep_from_star_deg": round(sep_deg(o["ra"], o["dec"], p["star_ra"], p["star_dec"]), 4),
                    "same_name_root": norm(o["target"]).startswith(norm(p["base"]))})
    return sorted(out, key=lambda x: x["mjd"])


POINT_COLS = ["telescope", "band", "target", "matched_spelling", "mjd", "mjd_last", "n_files", "center_freq", "ra", "dec",
              "simbad_main_id", "simbad_otype", "pos_source", "gaia_dr4_source_id", "star_ra", "star_dec",
              "offset_arcmin", "off_east_arcmin", "off_north_arcmin", "fwhm_arcmin", "offset_fwhm", "beam_gain",
              "flag", "in_price2020", "price_row", "price_offset_arcmin", "alt_j2000_nopm_arcmin", "alt_of_date_arcmin",
              "alt_b1950_arcmin", "rec_ra_sexa", "rec_dec_sexa", "star_ra_sexa", "star_dec_sexa", "pmra", "pmdec",
              "anomaly", "error_family", "n_positions_in_scan", "scan_note", "file_types", "pos_spread_arcsec", "url"]
FLAG_COLS = POINT_COLS[:-1] + ["ra_digit_diff", "dec_digit_diff", "same_target_other_pointings",
                               "same_target_good_pointings", "same_target_good_bands", "same_target_flagged_bands",
                               "stars_near_recorded_position", "off_partners", "url"]


def fmt(v):
    if isinstance(v, float):
        return f"{v:.7g}" if abs(v) < 1e4 else f"{v:.10g}"
    return "" if v is None else v


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([fmt(r.get(c)) for c in cols])


def quantiles(xs, qs=(0.05, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)):
    xs = sorted(xs)
    if not xs:
        return {}
    return {f"q{int(q * 100)}": xs[min(len(xs) - 1, int(q * len(xs)))] for q in qs}


def write_outputs(pts, on, counts, price, files) -> None:
    radio = [p for p in on if p["offset_fwhm"] is not None]
    flagged = [p for p in radio if p["flag"]]
    cone_path = CACHE / "cones.json"
    cones = json.loads(cone_path.read_text(encoding="utf-8")) if cone_path.exists() else {}
    by_tel = collections.defaultdict(list)
    for o in sorted(pts, key=lambda o: o["mjd"]):
        by_tel[o["telescope"]].append(o)
    by_tel = {k: (v, [o["mjd"] for o in v]) for k, v in by_tel.items()}
    for p in flagged:
        key = f"{p['ra']:.5f},{p['dec']:.5f},{0.5 * p['fwhm_arcmin'] / 60:.4f}"
        if not p["error_family"].startswith("unexplained") or abs(p["dec"]) > 90:
            p["stars_near_recorded_position"] = "(not searched: mechanism identified)"
        elif key not in cones:
            cones[key] = cone_stars(p["ra"], p["dec"], 0.5 * p["fwhm_arcmin"] / 60)
            cone_path.write_text(json.dumps(cones, indent=0), encoding="utf-8")
        if key in cones:
            p["stars_near_recorded_position"] = "; ".join(
                f"{c['main_id']} ({float(c['d']) * 60:.2f}' V={c.get('vmag') or '?'})" for c in cones[key][:5]) or "none"
        ctx = cadence_context(p, by_tel)
        p["cadence"] = ctx
        p["off_partners"] = "; ".join(f"{c['target']}@{c['mjd']:.4f} sepON={c['sep_from_recorded_on_deg']:.3f}d "
                                      f"sepStar={c['sep_from_star_deg']:.3f}d" for c in ctx if c["is_off"]
                                      and c["same_name_root"])
    write_csv(RESULTS / "pointings.csv", on, POINT_COLS)
    write_csv(RESULTS / "flagged.csv", sorted(flagged, key=lambda p: -p["offset_fwhm"]), FLAG_COLS)
    # ---- summary
    S = {"date": time.strftime("%Y-%m-%d"), "files": len(files), "pointings": len(pts), "counts": dict(counts)}
    S["on_star_pointings_by_telescope_band"] = dict(collections.Counter(f"{p['telescope']}:{p['band']}" for p in on))
    S["position_source"] = dict(collections.Counter(p["pos_source"] for p in on))
    S["radio_on_star_pointings"] = len(radio)
    S["radio_distinct_stars"] = len({norm(p["base"]) for p in radio})
    S["offset_fwhm_quantiles"] = quantiles([p["offset_fwhm"] for p in radio])
    S["offset_arcsec_quantiles"] = quantiles([60 * p["offset_arcmin"] for p in radio])
    S["apf_offset_arcmin_quantiles"] = quantiles([p["offset_arcmin"] for p in on if p["telescope"] == "APF"])
    S["apf_pointings"] = sum(p["telescope"] == "APF" for p in on)
    S["apf_over_1arcmin"] = sum(p["telescope"] == "APF" and p["offset_arcmin"] > 1 for p in on)
    hist_edges = [0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2, 5, 1e9]
    S["offset_fwhm_histogram"] = {f"{a}-{b}": sum(a <= p["offset_fwhm"] < b for p in radio)
                                  for a, b in zip(hist_edges[:-1], hist_edges[1:])}
    S["flag_counts"] = dict(collections.Counter(p["flag"] for p in radio if p["flag"]))
    S["flagged_distinct_stars"] = len({norm(p["base"]) for p in flagged})
    S["flagged_by_telescope_band"] = {k: {"flagged": sum(f"{p['telescope']}:{p['band']}" == k for p in flagged),
                                          "total": sum(f"{p['telescope']}:{p['band']}" == k for p in radio)}
                                      for k in sorted({f"{p['telescope']}:{p['band']}" for p in radio})}
    S["flagged_in_price2020"] = sum(p["in_price2020"] for p in flagged)
    S["flagged_in_price2020_by_flag"] = dict(collections.Counter(p["flag"] for p in flagged if p["in_price2020"]))
    S["price2020_rows"] = len(price)
    S["price2020_matched_pointings"] = sum(p["in_price2020"] for p in radio)
    rows = collections.defaultdict(list)
    for p in radio:
        if p["price_row"]:
            rows[p["price_row"]].append(p)
    S["price2020_cadences_matched"] = len(rows)
    S["price2020_cadences_with_flagged_on_scan"] = sum(any(p["flag"] for p in v) for v in rows.values())
    S["price2020_cadences_by_telescope_band"] = {
        k: {"matched": sum(r.startswith(k + "|") for r in rows),
            "with_flagged_on_scan": sum(r.startswith(k + "|") and any(p["flag"] for p in v) for r, v in rows.items()),
            "by_family": dict(collections.Counter(
                next((p["error_family"] for p in v if p["flag"]), "none") for r, v in rows.items() if r.startswith(k + "|")))}
        for k in sorted({r.rsplit("|", 2)[0] for r in rows})}
    S["price2020_cadences_unmatched"] = len(price) - len(rows)
    # direction of the flagged offsets
    fams = sorted({p["error_family"] or "none" for p in on})
    S["error_family_by_telescope"] = {
        f: {t: {"all": sum(p["telescope"] == t and (p["error_family"] or "none") == f for p in on),
                "flagged": sum(p["telescope"] == t and (p["error_family"] or "none") == f and bool(p["flag"]) for p in on),
                "in_price2020": sum(p["telescope"] == t and (p["error_family"] or "none") == f and p["in_price2020"]
                                    for p in on),
                "flagged_in_price2020": sum(p["telescope"] == t and (p["error_family"] or "none") == f and bool(p["flag"])
                                            and p["in_price2020"] for p in on),
                "distinct_stars": len({norm(p["base"]) for p in on if p["telescope"] == t
                                       and (p["error_family"] or "none") == f}),
                "mjd_range": [min([p["mjd"] for p in on if p["telescope"] == t and (p["error_family"] or "none") == f]
                                  or [None]),
                              max([p["mjd"] for p in on if p["telescope"] == t and (p["error_family"] or "none") == f]
                                  or [None])]}
            for t in ("GBT", "Parkes", "APF")} for f in fams}
    south = [p for p in on if p["star_dec"] < 0 and p["telescope"] in ("GBT", "Parkes")]
    S["southern_radio_pointings"] = len(south)
    S["southern_radio_pointings_with_sign_error"] = sum(p["error_family"] in (
        "A_sign_on_degrees_decimal", "B_sign_on_degrees_packed", "F_sign_lost", "undecoded_packed_value") for p in south)
    S["northern_radio_pointings_flagged"] = sum(p["star_dec"] >= 0 and bool(p["flag"]) for p in radio)
    S["northern_radio_pointings"] = sum(p["star_dec"] >= 0 for p in radio)
    S["flagged_direction"] = dict(collections.Counter(
        "dec" if abs(p["off_north_arcmin"]) > 3 * abs(p["off_east_arcmin"]) else
        "ra" if abs(p["off_east_arcmin"]) > 3 * abs(p["off_north_arcmin"]) else "both" for p in flagged))
    S["flagged_alt_hypotheses_within_0.1fwhm"] = {
        h: sum(p[f"alt_{h}_arcmin"] < 0.1 * p["fwhm_arcmin"] for p in flagged) for h in ("j2000_nopm", "of_date", "b1950")}
    S["flagged_by_mjd_day"] = dict(sorted(collections.Counter(int(p["mjd"]) for p in flagged).items()))
    day_tot = collections.Counter(int(p["mjd"]) for p in radio)
    S["flagged_days_total_on_star_pointings"] = {d: day_tot[d] for d in S["flagged_by_mjd_day"]}
    S["flagged_with_good_pointing_of_same_star"] = sum(bool(p.get("same_target_good_pointings")) for p in flagged)
    S["flagged_stars_with_catalogued_star_nearer_recorded_position"] = None   # filled in by hand-checks in REPORT.md
    S["requests"] = dict(STATS)
    (RESULTS / "summary.json").write_text(json.dumps(S, indent=1, default=str), encoding="utf-8")
    (CACHE / "flagged_cadences.json").write_text(json.dumps(
        {f"{p['telescope']}:{p['target']}:{p['mjd']:.5f}": [c for c in p["cadence"] if c["is_off"] or c["same_name_root"]]
         for p in flagged}, indent=0), encoding="utf-8")
    log(f"{len(radio)} radio ON star pointings; flagged {S['flag_counts']}; in Price 2020: {S['flagged_in_price2020']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", choices=["enumerate", "resolve", "analyse", "all"])
    a = ap.parse_args(argv)
    if a.stage in ("enumerate", "all") and not (CACHE / "files.json.gz").exists() or a.stage == "enumerate":
        enumerate_archive()
    if a.stage in ("resolve", "all"):
        resolve()
    if a.stage in ("analyse", "all"):
        analyse()
    return 0


if __name__ == "__main__":
    sys.exit(main())
