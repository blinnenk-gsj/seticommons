"""SETI-Ellipsoid crossing windows for rule A of the alert-stream search (star list v0).

A sender that times a signal to a conspicuous event (a supernova, a gamma-ray burst, a kilonova) is seen from Earth
at a predictable time. For an event at distance D seen by us at t_E, and a star at distance d separated from the
event by angle theta on our sky, the signal arrives at

    t = t_E + [d + sqrt(D^2 + d^2 - 2 D d cos theta) - D] / c,

which for extragalactic events (D >> d) is t_E + d (1 - cos theta) / c. The crossing-time error comes from the
parallax error: sigma_t = (t - t_E) * parallax_error / parallax (first order; the anchor distance error is
negligible for D >> d).

Star list v0 (frozen in ellipsoid_stars.csv.gz, built once by `python ellipsoid.py build`):
  * Gaia DR4 gaia_source, parallax >= 8 mas (d <= 125 pc), parallax_over_error >= 10,
    unreliable_astrometry = 'false', 12.5 <= phot_g_mean_mag <= 20.5, dec >= -32 (the ZTF sky);
  * every anchor in ANCHORS; a star-anchor pair is kept if its window [t - h, t + h], h = max(sigma_t, 30 d),
    overlaps the ZTF public-alert era ERA_JD and sigma_t <= 180 d.
Larger distances (parallax < 8 mas) are not in v0: the anonymous Gaia TAP stops jobs after 60 s and returns at
most 50,000 rows, and the cone queries they need did not finish (2026-12-09). The full list is the job of the SETI Commons tool problem
core-tool-seti-ellipsoid-crossing-catalogue; when it is published, the list is replaced by a dated amendment
before any shard that has not yet run.

    python ellipsoid.py build            # Gaia TAP -> ellipsoid_stars.csv.gz (192 HEALPix level-2 pixels, ~20 s each)
    python ellipsoid.py summary          # counts per anchor
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import USER_AGENT   # noqa: E402

TAP = "https://gea.esac.esa.int/tap-server/tap"
STAR_FILE = HERE / "ellipsoid_stars.csv.gz"
STAR_LIST_VERSION = "v0 (Gaia DR4, parallax >= 8 mas, built 2026-12-09)"

LY_PER_PC = 3.261563777
DAYS_PER_YEAR = 365.25
MIN_HALF_WIDTH_D = 30.0      # window half-width is max(sigma_t, 30 d)
MAX_SIGMA_D = 180.0          # star-anchor pairs with sigma_t above this are dropped
ERA_JD = (2458270.5, 2461771.5)   # 2018-06-01 (first public alerts) to 2027-12-31

# Anchors: conspicuous events seen from Earth. t_jd = first detection or trigger (UTC). dist_kpc None = extragalactic
# (D >> d formula). Positions ICRS degrees.
ANCHORS = [
    {"name": "SN1987A", "ra": 83.86675, "dec": -69.26974, "t_jd": 2446849.816, "dist_kpc": 49.59,
     "note": "LMC; first neutrino/optical detection 1987-02-23.3 UT; LMC distance Pietrzynski et al. 2019"},
    {"name": "SN2011fe", "ra": 210.77400, "dec": 54.27367, "t_jd": 2455797.667, "dist_kpc": None,
     "note": "M101; discovery 2011-08-24.17 UT (Nugent et al. 2011)"},
    {"name": "SN2014J", "ra": 148.92558, "dec": 69.67389, "t_jd": 2456679.31, "dist_kpc": None,
     "note": "M82; discovery 2014-01-21.81 UT (Fossey et al.)"},
    {"name": "AT2017gfo", "ra": 197.45037, "dec": -23.38148, "t_jd": 2457983.0285, "dist_kpc": None,
     "note": "GW170817 / NGC 4993; GW trigger 2017-08-17 12:41:04 UT"},
    {"name": "GRB221009A", "ra": 288.26452, "dec": 19.77350, "t_jd": 2459862.0535, "dist_kpc": None,
     "note": "brightest GRB recorded; Fermi-GBM trigger 2022-10-09 13:16:59 UT"},
    {"name": "SN2023ixf", "ra": 210.91067, "dec": 54.31165, "t_jd": 2460084.227, "dist_kpc": None,
     "note": "M101; discovery 2023-05-19.73 UT (Itagaki)"},
]

GAIA_COLUMNS = ["source_id", "ra", "dec", "pmra", "pmdec", "parallax", "parallax_error", "phot_g_mean_mag",
                "ref_epoch"]
OUT_COLUMNS = ["source_id", "anchor", "ra", "dec", "pmra", "pmdec", "ref_epoch", "parallax", "phot_g_mean_mag",
               "theta_deg", "t_cross_jd", "sigma_t_d", "t_lo_jd", "t_hi_jd"]


def unit(ra, dec):
    ra, dec = np.radians(ra), np.radians(dec)
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], axis=-1)


def crossing(anchor: dict, ra, dec, parallax_mas, parallax_error_mas):
    """(theta_deg, t_cross_jd, sigma_t_d) for stars against one anchor (numpy arrays)."""
    ra, dec = np.asarray(ra, float), np.asarray(dec, float)
    plx = np.asarray(parallax_mas, float)
    cos_t = np.clip(unit(ra, dec) @ unit(anchor["ra"], anchor["dec"]), -1.0, 1.0)
    d_ly = 1000.0 / plx * LY_PER_PC
    if anchor.get("dist_kpc"):
        big_d = anchor["dist_kpc"] * 1000.0 * LY_PER_PC
        dt_yr = d_ly + np.sqrt(big_d ** 2 + d_ly ** 2 - 2 * big_d * d_ly * cos_t) - big_d
    else:
        dt_yr = d_ly * (1.0 - cos_t)
    t = anchor["t_jd"] + dt_yr * DAYS_PER_YEAR
    sig = np.abs(dt_yr) * DAYS_PER_YEAR * np.asarray(parallax_error_mas, float) / plx
    return np.degrees(np.arccos(cos_t)), t, sig


def windows(stars: list[dict]) -> list[dict]:
    """Star-anchor rows whose window overlaps ERA_JD (stars: dicts with GAIA_COLUMNS as floats/ints)."""
    if not stars:
        return []
    arr = {k: np.array([float(s[k]) for s in stars]) for k in GAIA_COLUMNS if k != "source_id"}
    out = []
    for a in ANCHORS:
        th, t, sig = crossing(a, arr["ra"], arr["dec"], arr["parallax"], arr["parallax_error"])
        h = np.maximum(sig, MIN_HALF_WIDTH_D)
        keep = (sig <= MAX_SIGMA_D) & (t + h >= ERA_JD[0]) & (t - h <= ERA_JD[1]) & (t > a["t_jd"])
        for i in np.nonzero(keep)[0]:
            s = stars[i]
            out.append({"source_id": int(s["source_id"]), "anchor": a["name"], "ra": float(s["ra"]),
                        "dec": float(s["dec"]), "pmra": float(s["pmra"]), "pmdec": float(s["pmdec"]),
                        "ref_epoch": float(s["ref_epoch"]), "parallax": float(s["parallax"]),
                        "phot_g_mean_mag": float(s["phot_g_mean_mag"]), "theta_deg": round(float(th[i]), 6),
                        "t_cross_jd": round(float(t[i]), 4), "sigma_t_d": round(float(sig[i]), 3),
                        "t_lo_jd": round(float(t[i] - h[i]), 4), "t_hi_jd": round(float(t[i] + h[i]), 4)})
    out.sort(key=lambda r: (r["source_id"], r["anchor"]))
    return out


def load_list(path=STAR_FILE) -> list[dict]:
    """The frozen star list as dicts (numbers parsed)."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["source_id"] = int(r["source_id"])
        for k in OUT_COLUMNS[2:]:
            r[k] = float(r[k])
    return rows


# ------------------------------------------------------------------ building the list (run once, not per shard)

def _get(url: str, timeout: float = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (500, 502, 503, 504) and attempt < 4:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    raise AssertionError


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def tap_async(adql: str, timeout: float = 900) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    req = urllib.request.Request(TAP + "/async", data=data, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
            loc = r.headers.get("Location") or r.geturl()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303):
            raise
        loc = e.headers.get("Location")
    t0, wait = time.time(), 2.0
    while True:
        phase = _get(loc + "/phase").decode().strip()
        if phase == "COMPLETED":
            break
        if phase in ("ERROR", "ABORTED"):
            xml = _get(loc).decode("utf-8", "replace")
            msg = re.findall(r"<uws:message><!\[CDATA\[(.*?)\]\]>", xml, re.S)
            m = msg[0] if msg else xml
            raise RuntimeError(f"TAP job {phase}: {m[:120]} ... {m[-200:]}")
        if time.time() - t0 > timeout:
            raise TimeoutError(phase)
        time.sleep(wait)
        wait = min(wait * 1.5, 15)
    return list(csv.DictReader(io.StringIO(_get(loc + "/results/result", 600).decode("utf-8"))))


SID_PER_L12 = 1 << 35          # Gaia source_id = HEALPix level-12 nested index x 2^35 + running number
PIX_LEVEL = 2                  # one TAP job per HEALPix level-2 pixel (192 pixels, about 215 deg^2 each)
ROW_CAP = 50000                # the anonymous TAP returns at most this many rows


def adql_pixel(pix: int, level: int = PIX_LEVEL) -> str:
    """Sample cuts for the Gaia sources of one HEALPix pixel, selected by source_id range (the archive answers this
    through its primary key in about 20 s; declination bands often hit the 60 s job limit)."""
    width = SID_PER_L12 * 4 ** (12 - level)
    return (f"SELECT {', '.join(GAIA_COLUMNS)} FROM gaiadr4.gaia_source WHERE source_id >= {pix * width} "
            f"AND source_id < {(pix + 1) * width} AND parallax >= 8 AND parallax_over_error >= 10 "
            f"AND unreliable_astrometry = 'false' AND phot_g_mean_mag BETWEEN 12.5 AND 20.5")


def _pixel(pix: int, cache: Path, level: int = PIX_LEVEL) -> list[dict]:
    p = cache / f"gaia_l{level}_{pix:05d}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    rows, err = None, None
    for attempt in range(4):
        t = time.time()
        try:
            rows = tap_async(adql_pixel(pix, level))
            break
        except RuntimeError as e:   # the anonymous TAP stops jobs after 60 s, or aborts them when busy
            err = e
            print(f"pixel {level}/{pix}: {str(e)[-100:]}", flush=True)
            time.sleep(30)
    if rows is None or len(rows) >= ROW_CAP:
        if level >= 5:
            raise RuntimeError(f"pixel {level}/{pix} failed: {err}")
        return [r for k in range(4) for r in _pixel(4 * pix + k, cache, level + 1)]
    print(f"pixel {level}/{pix}: {len(rows)} stars ({time.time() - t:.0f} s)", flush=True)
    p.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def build(path=STAR_FILE, workers: int = 2, cache: Path = HERE / "gaia_cache") -> int:
    """Query every level-2 pixel (`workers` TAP jobs at a time; finished pixels are kept in `cache`, so a restart
    resumes), keep dec >= -32, and write the star-anchor windows."""
    from concurrent.futures import ThreadPoolExecutor
    cache.mkdir(exist_ok=True)
    with ThreadPoolExecutor(workers) as ex:
        parts = list(ex.map(lambda q: _pixel(q, cache), range(12 * 4 ** PIX_LEVEL)))
    stars = [r for part in parts for r in part if float(r["dec"]) >= -32]
    rows = windows(stars)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(OUT_COLUMNS)
    for r in rows:
        w.writerow([r[k] for k in OUT_COLUMNS])
    with gzip.GzipFile(path, "wb", mtime=0) as f:
        f.write(buf.getvalue().encode("utf-8"))
    print(f"{len(stars)} Gaia stars, {len(rows)} star-anchor windows -> {path}")
    return len(rows)


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        build()
    elif sys.argv[1:] == ["summary"]:
        import collections
        rows = load_list()
        c = collections.Counter(r["anchor"] for r in rows)
        print(len(rows), "windows,", len({r["source_id"] for r in rows}), "stars", dict(c))
        lo = min(r["t_lo_jd"] for r in rows)
        print("median half-width d", float(np.median([(r["t_hi_jd"] - r["t_lo_jd"]) / 2 for r in rows])))
    else:
        print(__doc__)
