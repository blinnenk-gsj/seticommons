"""Search for every Gaia DR4 star that Breakthrough Listen has already observed by accident: the stars inside the
primary beam of each public BL pointing, with the EIRP threshold a narrowband signal from each would need to be
detected (SETI Commons core search core-bl-per-pointing-bycatch-eirp-limits).

One shard is a fixed list of BL target names (shards.json). For each name the pipeline asks the BL open-data API for
its files, reads the header of each high-spectral-resolution file (one 64 kB range request: frequency coverage,
channel width, integration time, header position), groups the files into pointings (telescope, band, beam position,
session), runs one Gaia DR4 cone search per distinct beam position, and writes one row per pointing and one row per
reliable Gaia DR4 star inside 1.5 x the half-power radius, with its distance, offset, beam attenuation and EIRP
threshold. Search status per pointing: `published` (an ON pointing of a cadence in a published search, with that
paper's S/N threshold), `openseti` (searched by a SETI Commons run listed in published/openseti_runs.csv) or
`unsearched` (threshold only, not a limit). The pre-registered rules and constants are in preregistration.md; the
numbers there and here must agree.

Usage (from this folder):
    python search.py --shard t60                          # live: BL API + file headers + Gaia DR4 TAP
    python search.py --shard t60 --save-input cache       # also keep the inputs (one gzipped JSON)
    python search.py --shard t60 --input cache            # offline rerun from the saved inputs, same digest
Writes out/<shard>.csv (canonical output) and out/<shard>.answer.json (shard answer).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import canonical   # noqa: E402
import bldata   # noqa: E402

# ------------------------------------------------------------------ pre-registered constants (see preregistration.md)
DATA_RELEASE = ("Breakthrough Listen open-data API (seti.berkeley.edu/opendata/api, file records and file headers) "
                "and Gaia DR4 (2026-12-02) gaiadr4.gaia_source via the ESA Gaia archive TAP service")
TELESCOPES = ("GBT", "Parkes")
CAL_PREFIXES = ("CAL", "DIAG_", "PSR_")       # calibrator and diagnostic targets: listed, no star rows
POS_TOL_ARCSEC = 5.0          # files within this distance of each other are one beam position
SESSION_GAP_D = 0.25          # scans of one position and band less than 6 h apart are one session (pointing)
SCAN_ROUND_D = 1e-5           # files whose MJD agrees to 1e-5 d (0.86 s) belong to one scan
SEARCH_RADIUS_HWHM = 1.5      # stars within 1.5 x the half-power radius (0.75 FWHM) at the band centre
CONE_PAD_DEG = 1.0 / 60.0     # extra cone radius so that proper motion cannot move a star across the edge
PARALLAX_OVER_ERROR_MIN = 5.0
SNR_REFERENCE = 10.0          # S/N used for `unsearched` thresholds (threshold only; not a limit)
NPOL = 2
PC_M = 3.0856775814913673e16
JY = 1e-26
GAIA_EPOCH = 2017.5           # gaiadr4.gaia_source ref_epoch (checked per row)
POSITION_FLAG_FWHM = 0.1      # header position more than 0.1 FWHM from the API position: pointing flagged, no limit
# Amendment 2026-12-10 (pipeline v2): declination corrections from the BL pointing audit (searches/bl-pointing-audit).
# Southern records of GBT 2016-2021 and Parkes 2017-2021 carry exact sign-conversion errors. A file listed in the
# table with a corrected declination is used at that declination; a listed file without one, and an unlisted file
# with a negative declination inside the telescope's audit window, keeps its recorded position and is flagged.
POSITION_CORRECTIONS = "data/position_corrections_2026-12-10.csv.gz"
AUDIT_WINDOWS_MJD = {"GBT": (57421.2, 59434.5), "Parkes": (57777.5, 59338.7)}
HEADER_SAME_ARCSEC = 5.0      # a header position this close to the recorded API position carries the same error

# Receivers: (telescope, band) -> nominal range (MHz), SEFD (Jy) and its source, beam FWHM rule.
# Band is decided from the frequency centre of the file's header coverage.
BANDS = {
    ("GBT", "L"): dict(lo=1000, hi=1950, sefd=10.0, sefd_ref="price2020breakthrough Table 1 (Tsys 25 K)"),
    ("GBT", "S"): dict(lo=1950, hi=3000, sefd=10.0, sefd_ref="price2020breakthrough Table 1 (Tsys 25 K)"),
    ("GBT", "C"): dict(lo=3800, hi=8100, sefd=13.0, sefd_ref="provisional: Tsys 25 K / gain 1.9 K/Jy (GBT Proposer's Guide 2026, Table 3)"),
    ("GBT", "X"): dict(lo=8100, hi=12500, sefd=16.0, sefd_ref="provisional: Tsys 30 K / gain 1.9 K/Jy (GBT Proposer's Guide 2026, Table 3)"),
    ("Parkes", "21cm"): dict(lo=1150, hi=1650, sefd=30.0, sefd_ref="provisional: multibeam Tsys 21 K / gain 0.7 K/Jy"),
    ("Parkes", "10cm"): dict(lo=2550, hi=3600, sefd=34.0, sefd_ref="price2020breakthrough Table 1 (Tsys 35 K)"),
    ("Parkes", "UWL"): dict(lo=650, hi=4100, sefd=40.0, sefd_ref="provisional: UWL, band-averaged"),
}
UWL_SPAN_MHZ = 1000.0         # a Parkes scan whose files span more than this is the UWL receiver


def fwhm_arcmin(telescope: str, f_mhz: float) -> float:
    """Primary-beam FWHM. GBT: 12.60 arcmin / f[GHz] (GBT Proposer's Guide, Gregorian feeds, edge taper 14 dB).
    Parkes: 14.0 arcmin x (1382 MHz / f) (multibeam central beam at 1.382 GHz, scaled as 1/f)."""
    if telescope == "GBT":
        return 12.60 / (f_mhz / 1000.0)
    return 14.0 * 1382.0 / f_mhz


def beam_response(offset_arcmin: float, fwhm: float) -> float:
    """Gaussian primary-beam response (1 on axis, 0.5 at FWHM/2). Sidelobes are not modelled."""
    return math.exp(-4.0 * math.log(2.0) * (offset_arcmin / fwhm) ** 2)


def flux_min(snr: float, sefd: float, chan_hz: float, t_s: float) -> float:
    """Minimum detectable flux (W m^-2) of a signal no wider than one channel: S/N x SEFD x sqrt(dnu/(npol t)) x 1e-26
    (the radiometer equation used by enriquez2017breakthrough and price2020breakthrough, signal width = channel)."""
    return snr * sefd * math.sqrt(chan_hz / (NPOL * t_s)) * JY


def eirp_min(dist_pc: float, fmin: float, atten: float) -> float:
    """EIRP_min = 4 pi d^2 F_min / B(theta), W."""
    d = dist_pc * PC_M
    return 4.0 * math.pi * d * d * fmin / atten


# ------------------------------------------------------------------ names, published samples

_SUFFIX = re.compile(r"(_OFF|_ON|_R|_S|_B\d+|_\d{4}\.\d{4}|_\d+)$", re.I)


def base_name(name: str) -> str:
    """Target name without the BL suffixes _OFF, _ON, _R, _S, _B<n>, _<nnnn.nnnn>, _<n> (repeatedly)."""
    n = name.strip()
    while True:
        m = _SUFFIX.search(n)
        if not m or m.start() == 0:
            return n.replace(" ", "").upper()
        n = n[:m.start()]


def is_calibrator(name: str) -> bool:
    return name.upper().startswith(CAL_PREFIXES)


def _sexa(v: str, hours: bool) -> float:
    sign = -1.0 if v.strip().startswith("-") else 1.0
    parts = [abs(float(x)) for x in v.strip().lstrip("+-").split(":")]
    x = parts[0] + parts[1] / 60.0 + (parts[2] if len(parts) > 2 else 0.0) / 3600.0
    return sign * x * (15.0 if hours else 1.0)


def load_published(folder: Path = HERE / "published") -> dict:
    """{(telescope, band, BASENAME): [(mjd_start, paper, snr, ra, dec)]} from the published-cadence tables."""
    out = {}
    with open(folder / "price2020_cadences.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault((r["telescope"], r["band"], base_name(r["target"])), []).append(
                (float(r["mjd_start"]), r["paper"], 10.0, _sexa(r["ra_hms"], True), _sexa(r["dec_dms"], False)))
    runs = folder / "openseti_runs.csv"
    if runs.exists():
        with open(runs, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out.setdefault((r["telescope"], r["band"], base_name(r["target"])), []).append(
                    (float(r["mjd_start"]), "openseti:" + r["run_id"], float(r["snr"]), float(r["ra"]),
                     float(r["dec"])))
    return out


def load_events(folder: Path = HERE / "published") -> list[dict]:
    with open(folder / "published_events.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# Published cadence: ON scans start at mjd_start and the six-scan cadence lasts about 35 min. The pointing must be
# within ON_MATCH_ARCMIN of the cadence target's position (OFF positions, 0.5 deg or more away, never match).
CADENCE_BEFORE_D, CADENCE_AFTER_D = 0.003, 0.06
ON_MATCH_ARCMIN = 1.0


def search_status(tel: str, band: str, target: str, mjds: list[float], published: dict,
                  ra: float | None = None, dec: float | None = None):
    """('published'|'openseti'|'unsearched', reference, S/N): published if a scan of this pointing falls in a
    published cadence of the same target, telescope and band, and the pointing is at the target's position."""
    for mjd0, ref, snr, ra0, dec0 in sorted(published.get((tel, band, base_name(target)), [])):
        if ra is not None and sep_arcsec(ra, dec, ra0, dec0) > ON_MATCH_ARCMIN * 60.0:
            continue
        if any(mjd0 - CADENCE_BEFORE_D <= m <= mjd0 + CADENCE_AFTER_D for m in mjds):
            return ("openseti" if ref.startswith("openseti:") else "published"), ref, snr
    return "unsearched", "", SNR_REFERENCE


# ------------------------------------------------------------------ grouping

def sep_arcsec(ra1, dec1, ra2, dec2) -> float:
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    s = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(s)))) * 3600.0


HIRES_MAX_CHAN_HZ = 10.0     # a file is used only if its header says the channels are at most this wide
_PRODUCT = re.compile(r"\.000(\d)\.")


def file_product(url: str) -> str:
    """'hires' (.0000. or _fine.), 'other' (.0001./.0002./..., _mid., _time.) or 'unknown' (no product tag, e.g.
    the Parkes blcNN_<target>_<date>.fil files): unknown files are read and kept if their header is high-res."""
    f = url.rsplit("/", 1)[-1]
    m = _PRODUCT.search(f)
    if m:
        return "hires" if m.group(1) == "0" else "other"
    if "_fine." in f:
        return "hires"
    if "_mid." in f or "_time." in f:
        return "other"
    return "unknown"


def is_hires(url: str) -> bool:
    return file_product(url) == "hires"


def band_of(tel: str, f_mhz: float, uwl: bool) -> str:
    if tel == "Parkes" and uwl:
        return "UWL"
    for (t, b), v in BANDS.items():
        if t == tel and b != "UWL" and v["lo"] <= f_mhz < v["hi"]:
            return b
    return "other"


def header_files(records: dict) -> list[str]:
    """The files whose header is read: every high-spectral-resolution product (.0000. or _fine.) of GBT and Parkes,
    one per (scan, beam position, frequency) — filterbank preferred over HDF5 when both exist — and every file with
    no product tag (its header decides)."""
    best = {}
    for name in sorted(records):
        for r in records[name]["data"]:
            if r.get("telescope") not in TELESCOPES or r.get("file_type") not in ("HDF5", "filterbank"):
                continue
            prod = file_product(r["url"])
            if prod == "other":
                continue
            k = (r["telescope"], round(r["mjd"] / SCAN_ROUND_D), round(r["ra"], 3), round(r["decl"], 3),
                 round(r["center_freq"] / 25.0), r["url"] if prod == "unknown" else "")
            pref = (0 if r["file_type"] == "filterbank" else 1, r["url"])
            if k not in best or pref < best[k][0]:
                best[k] = (pref, r["url"])
    return sorted(v[1] for v in best.values())


_CORRECTIONS = None


def load_corrections(path: Path = HERE / POSITION_CORRECTIONS) -> dict:
    """{url: (dec_corrected or None, mechanism)} from the pointing audit's table."""
    global _CORRECTIONS
    if _CORRECTIONS is None:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
            _CORRECTIONS = {r["url"]: (float(r["dec_corrected"]) if r["dec_corrected"] else None, r["mechanism"])
                            for r in csv.DictReader(f)}
    return _CORRECTIONS


def corrected(r: dict, h: dict) -> tuple[dict, dict, str, str]:
    """The file record and header with the audit's declination correction applied, the mechanism undone ("" if
    none) and a note: "" (position usable), "uncheckable" (the audit found the record wrong but cannot undo it) or
    "unverified" (southern record inside the audit window that the audit could not check)."""
    c = load_corrections().get(r["url"])
    if c is None:
        w = AUDIT_WINDOWS_MJD.get(r["telescope"])
        note = "unverified" if (r["decl"] < 0 and w and w[0] <= r["mjd"] <= w[1]) else ""
        return r, h, "", note
    dec, mech = c
    if dec is None:
        return r, h, "", "uncheckable"
    if mech == "none":
        return r, h, "", ""
    r2 = dict(r, decl=dec)
    h2 = h
    if h.get("src_ra") is not None and sep_arcsec(r["ra"], r["decl"], h["src_ra"], h["src_dec"]) <= HEADER_SAME_ARCSEC:
        h2 = dict(h, src_dec=dec)
    return r2, h2, mech, ""


def build_pointings(records: dict, headers: dict) -> list[dict]:
    """Group the shard's high-resolution files into pointings. records: {name: {"status", "data"}};
    headers: {url: header dict or {"error": ...}}. File positions are first corrected with the pointing audit's
    table (corrected())."""
    units = []     # one per high-res file with a usable header
    for name in sorted(records):
        if is_calibrator(name):
            continue
        for r0 in records[name]["data"]:
            h0 = headers.get(r0["url"])
            if not h0 or "error" in h0 or abs(h0["foff"]) * 1e6 > HIRES_MAX_CHAN_HZ:
                continue
            r, h, mech, note = corrected(r0, h0)
            units.append((name, dict(r, _dec_rec=r0["decl"], _mech=mech, _note=note), h))
    # UWL: a Parkes scan whose files span more than UWL_SPAN_MHZ
    span = {}
    for name, r, h in units:
        k = (r["telescope"], round(r["mjd"] / SCAN_ROUND_D))
        lo, hi = sorted((h["fch1"], h["fch1"] + h["foff"] * h["nchans"]))
        a, b = span.get(k, (lo, hi))
        span[k] = (min(a, lo), max(b, hi))
    groups = []    # each: dict(tel, band, ra, dec, scans {mjd_key: ...}, files, ...)
    for name, r, h in sorted(units, key=lambda u: (u[1]["telescope"], u[1]["mjd"], u[1]["ra"], u[1]["decl"], u[1]["url"])):
        tel = r["telescope"]
        lo, hi = sorted((h["fch1"], h["fch1"] + h["foff"] * h["nchans"]))
        sk = (tel, round(r["mjd"] / SCAN_ROUND_D))
        uwl = tel == "Parkes" and span[sk][1] - span[sk][0] > UWL_SPAN_MHZ
        band = band_of(tel, 0.5 * (lo + hi), uwl)
        g = None
        for cand in groups:
            if (cand["tel"] == tel and cand["band"] == band and r["mjd"] - cand["mjd_last"] <= SESSION_GAP_D
                    and sep_arcsec(cand["ra"], cand["dec"], r["ra"], r["decl"]) <= POS_TOL_ARCSEC):
                g = cand
                break
        if g is None:
            g = dict(tel=tel, band=band, ra=float(r["ra"]), dec=float(r["decl"]), mjd_first=float(r["mjd"]),
                     mjd_last=float(r["mjd"]), names=set(), scans={}, lo=lo, hi=hi, hdr_off=[],
                     dec_rec=float(r["_dec_rec"]), mechs=set(), notes=set())
            groups.append(g)
        if r["_mech"]:
            g["mechs"].add(r["_mech"])
        if r["_note"]:
            g["notes"].add(r["_note"])
        g["mjd_last"] = max(g["mjd_last"], float(r["mjd"]))
        g["names"].add(name)
        g["lo"], g["hi"] = min(g["lo"], lo), max(g["hi"], hi)
        s = g["scans"].setdefault(sk[1], dict(mjd=float(r["mjd"]), t=h["ntime"] * h["tsamp"], chan=abs(h["foff"]) * 1e6))
        s["t"] = min(s["t"], h["ntime"] * h["tsamp"])
        s["chan"] = max(s["chan"], abs(h["foff"]) * 1e6)
        if h.get("src_ra") is not None:
            g["hdr_off"].append(sep_arcsec(r["ra"], r["decl"], h["src_ra"], h["src_dec"]))
    out = []
    for g in groups:
        scans = [g["scans"][k] for k in sorted(g["scans"])]
        ts = sorted(s["t"] for s in scans)
        key = f"{g['tel']}:{g['band']}:{g['mjd_first']:.5f}:{g['ra']:.4f}{g['dec']:+.4f}"
        out.append(dict(key=key, tel=g["tel"], band=g["band"], ra=g["ra"], dec=g["dec"], mjd_first=g["mjd_first"],
                        mjd_last=g["mjd_last"], names=sorted(g["names"]), n_scans=len(scans),
                        mjds=[s["mjd"] for s in scans], t_scan=ts[len(ts) // 2], chan_hz=max(s["chan"] for s in scans),
                        lo=g["lo"], hi=g["hi"], hdr_off=max(g["hdr_off"]) if g["hdr_off"] else None,
                        dec_rec=g["dec_rec"], correction="".join(sorted(g["mechs"])),
                        note="uncheckable" if "uncheckable" in g["notes"] else "unverified" if g["notes"] else ""))
    return sorted(out, key=lambda p: p["key"])


def position_key(ra: float, dec: float) -> str:
    return f"{ra:.4f}{dec:+.4f}"


def cone_plan(pointings: list[dict]) -> dict:
    """{position key: (ra, dec, radius_deg)} — one cone per distinct beam position, wide enough for every band
    observed there (the lowest frequency has the widest beam)."""
    cones = {}
    for p in pointings:
        if p["band"] == "other":
            continue
        r = SEARCH_RADIUS_HWHM * 0.5 * fwhm_arcmin(p["tel"], 0.5 * (p["lo"] + p["hi"])) / 60.0 + CONE_PAD_DEG
        k = position_key(p["ra"], p["dec"])
        if k not in cones or r > cones[k][2]:
            cones[k] = (p["ra"], p["dec"], round(r, 5))
    return dict(sorted(cones.items()))


GAIA_COLUMNS = ["source_id", "ra", "dec", "parallax", "parallax_error", "parallax_over_error",
                "tentative_parallax_bias", "pmra", "pmdec", "phot_g_mean_mag", "ref_epoch"]


def cone_adql(ra: float, dec: float, radius: float, dec_band: tuple[float, float] | None = None) -> str:
    band = f"AND dec >= {dec_band[0]:.6f} AND dec < {dec_band[1]:.6f} " if dec_band else ""
    return (f"SELECT {', '.join(GAIA_COLUMNS)} FROM gaiadr4.gaia_source "
            f"WHERE 1=CONTAINS(POINT('ICRS',ra,dec),CIRCLE('ICRS',{ra:.6f},{dec:.6f},{radius:.5f})) "
            f"AND unreliable_astrometry='false' AND parallax_over_error > {PARALLAX_OVER_ERROR_MIN} "
            f"{band}ORDER BY source_id")


CONE_SPLIT = 4    # a cone the archive cannot answer within its 60 s limit is asked again as 4 declination bands
CONE_DEPTH = 3    # ... and each band that still times out as 4 narrower bands, at most 3 levels deep


def query_cone(ra: float, dec: float, radius: float, log=print, band=None, depth: int = 0) -> list[dict]:
    """Gaia DR4 rows of one cone (or of one declination band of it). The result does not depend on how the cone
    was split: rows are deduplicated by source_id and sorted by it."""
    q = cone_adql(ra, dec, radius, band)
    try:
        return bldata.tap_sync(q)
    except RuntimeError as e:
        if depth >= CONE_DEPTH:
            return bldata.tap_query(q)      # last resort: retries with pauses, then async
        log(f"    cone {ra:.4f} {dec:+.4f} r={radius} band={band}: {str(e)[:60]}; splitting into {CONE_SPLIT}")
    lo, hi = band or (dec - radius - 1e-6, dec + radius + 1e-6)
    edges = [lo + i * (hi - lo) / CONE_SPLIT for i in range(CONE_SPLIT + 1)]
    rows = {}
    for a, b in zip(edges[:-1], edges[1:]):
        for r in query_cone(ra, dec, radius, log, (a, b), depth + 1):
            rows[int(r["source_id"])] = r
    return [rows[k] for k in sorted(rows)]


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def mjd_to_year(mjd: float) -> float:
    return 2000.0 + (mjd - 51544.5) / 365.25


def star_rows(p: dict, stars: list[dict], status: str, snr: float) -> list[dict]:
    """Stars of one pointing: offset at the observation epoch (Gaia position moved by its proper motion), beam
    response at the band centre and at the top of the band, distance from the bias-corrected parallax, EIRP threshold."""
    fc = 0.5 * (p["lo"] + p["hi"])
    fw_c, fw_top = fwhm_arcmin(p["tel"], fc), fwhm_arcmin(p["tel"], p["hi"])
    rmax = SEARCH_RADIUS_HWHM * 0.5 * fw_c
    sefd = BANDS[(p["tel"], p["band"])]["sefd"]
    fmin = flux_min(snr, sefd, p["chan_hz"], p["t_scan"])
    dt = mjd_to_year(p["mjd_first"])
    rows = []
    for s in stars:
        ra, dec, plx = _f(s["ra"]), _f(s["dec"]), _f(s["parallax"])
        if ra is None or dec is None or plx is None:
            continue
        ep = _f(s.get("ref_epoch")) or GAIA_EPOCH
        pmra, pmdec = _f(s.get("pmra")) or 0.0, _f(s.get("pmdec")) or 0.0
        yrs = dt - ep
        dec_t = dec + pmdec * yrs / 3.6e6
        ra_t = ra + pmra * yrs / 3.6e6 / max(1e-9, math.cos(math.radians(dec)))
        off = sep_arcsec(p["ra"], p["dec"], ra_t, dec_t) / 60.0
        if off > rmax:
            continue
        bias = _f(s.get("tentative_parallax_bias"))
        plx_c = plx - (bias if bias is not None else 0.0)
        if plx_c <= 0:
            continue
        d = 1000.0 / plx_c
        b_c, b_top = beam_response(off, fw_c), beam_response(off, fw_top)
        rows.append({"id": f"S|{p['key']}|{int(s['source_id'])}", "row_type": "star", "pointing": p["key"],
                     "source_id": int(s["source_id"]), "dist_pc": d, "offset_arcmin": off, "beam_atten": b_c,
                     "eirp_min_w": eirp_min(d, fmin, b_c), "eirp_min_band_top_w": eirp_min(d, fmin, max(b_top, 1e-300)),
                     "phot_g_mean_mag": _f(s.get("phot_g_mean_mag")), "zp_applied": bias is not None,
                     "parallax_over_error": _f(s.get("parallax_over_error"))})
    return rows


OUT_COLUMNS = ["id", "row_type", "pointing", "target", "telescope", "band", "mjd_first", "mjd_last", "n_scans",
               "t_scan_s", "chan_hz", "freq_lo_mhz", "freq_hi_mhz", "ra", "dec", "fwhm_arcmin", "sefd_jy", "snr",
               "status", "status_ref", "flux_min_w_m2", "header_offset_arcsec", "n_stars", "http_status", "n_files",
               "source_id", "dist_pc", "offset_arcmin", "beam_atten", "eirp_min_w", "eirp_min_band_top_w",
               "phot_g_mean_mag", "parallax_over_error", "zp_applied", "position_flag", "dec_recorded",
               "position_correction", "position_note"]


def score_shard(names: list[str], records: dict, headers: dict, cones: dict, published: dict, events: list[dict]):
    """All output rows of a shard, and the candidates (published events with bycatch stars in the beam)."""
    rows = []
    for name in names:
        rec = records.get(name, {"status": 0, "data": []})
        rows.append({"id": f"T|{name}", "row_type": "calibrator" if is_calibrator(name) else "target",
                     "target": name, "http_status": rec["status"], "n_files": len(rec["data"])})
    pts = build_pointings(records, headers)
    cands = []
    for p in pts:
        target = ";".join(p["names"])
        row = {"id": f"P|{p['key']}", "row_type": "pointing", "pointing": p["key"], "target": target,
               "telescope": p["tel"], "band": p["band"], "mjd_first": p["mjd_first"], "mjd_last": p["mjd_last"],
               "n_scans": p["n_scans"], "t_scan_s": p["t_scan"], "chan_hz": p["chan_hz"], "freq_lo_mhz": p["lo"],
               "freq_hi_mhz": p["hi"], "ra": p["ra"], "dec": p["dec"], "header_offset_arcsec": p["hdr_off"],
               "dec_recorded": p["dec_rec"], "position_correction": p["correction"], "position_note": p["note"]}
        if p["band"] == "other":
            row.update(status="unsupported-band")
            rows.append(row)
            continue
        status, ref, snr = "unsearched", "", SNR_REFERENCE
        for n in p["names"]:
            st = search_status(p["tel"], p["band"], n, p["mjds"], published, p["ra"], p["dec"])
            if st[0] != "unsearched":
                status, ref, snr = st
                break
        fc = 0.5 * (p["lo"] + p["hi"])
        sefd = BANDS[(p["tel"], p["band"])]["sefd"]
        cone = cones.get(position_key(p["ra"], p["dec"]))
        srows = star_rows(p, cone, status, snr) if cone is not None else []
        row.update(fwhm_arcmin=fwhm_arcmin(p["tel"], fc), sefd_jy=sefd, snr=snr, status=status, status_ref=ref,
                   flux_min_w_m2=flux_min(snr, sefd, p["chan_hz"], p["t_scan"]),
                   n_stars=len(srows) if cone is not None else None,
                   position_flag=bool(p["note"]) or (p["hdr_off"] is not None
                                                     and p["hdr_off"] > POSITION_FLAG_FWHM * 60.0 * fwhm_arcmin(p["tel"], fc)))
        rows.append(row)
        rows.extend(srows)
        if status == "published" and not row["position_flag"]:
            for e in events:
                if e["telescope"] != p["tel"] or e["band"] != p["band"] or base_name(e["target"]) not in {base_name(n) for n in p["names"]}:
                    continue
                m = _f(e.get("mjd"))
                if m is not None and not any(abs(m - x) <= CADENCE_AFTER_D for x in p["mjds"]):
                    continue
                by = [s for s in srows if s["offset_arcmin"] > 0.5]
                cands.append(canonical.candidate(
                    f"{p['key']}|{e['paper']}", float(len(by)), p["ra"], p["dec"], None, None,
                    candidate_class="published-event-bycatch", paper=e["paper"], target=target,
                    telescope=p["tel"], band=p["band"], event_freq_mhz=_f(e.get("freq_mhz")),
                    n_bycatch_stars=len(by), nearest_bycatch_pc=min((s["dist_pc"] for s in by), default=None),
                    paper_class=e.get("paper_class")))
    return rows, pts, cands


# ------------------------------------------------------------------ shard I/O

def shard_names(key: str) -> list[str]:
    table = json.loads((HERE / "shards.json").read_text(encoding="utf-8"))
    if key not in table:
        raise KeyError(f"shard '{key}' is not in shards.json")
    return list(table[key]["names"])


def fetch_shard(names: list[str], checkpoint: Path | None = None, log=print) -> dict:
    """Live inputs of one shard. With a checkpoint file, finished stages (API records, headers, cones) are saved
    as they complete and reused if the run is restarted, so an interrupted shard does not ask the archive again."""
    state = {"names": names, "records": {}, "headers": {}, "cones": {}}
    if checkpoint is not None and checkpoint.exists():
        with gzip.open(checkpoint, "rt", encoding="utf-8") as f:
            old = json.load(f)
        if old.get("names") == names:
            state = old
            log(f"  resuming from {checkpoint}: {len(state['records'])} names, {len(state['headers'])} headers, "
                f"{len(state['cones'])} cones done")

    def save():
        if checkpoint is not None:
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            tmp = checkpoint.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as f:
                json.dump(state, f, sort_keys=True, separators=(",", ":"))
            tmp.replace(checkpoint)

    t0 = time.time()
    for i, n in enumerate(names):
        if n in state["records"]:
            continue
        st, data = bldata.query_files(n)
        state["records"][n] = {"status": st, "data": data}
        log(f"  [{i + 1}/{len(names)}] {n}: HTTP {st}, {len(data)} files")
        if (i + 1) % 10 == 0:
            save()
    save()
    t_api = time.time()
    log(f"  API done in {t_api - t0:.0f} s")
    urls = [u for u in header_files(state["records"]) if u not in state["headers"] or "error" in state["headers"][u]]
    for i, u in enumerate(urls):
        try:
            state["headers"][u] = bldata.read_header(u)
        except Exception as e:   # noqa: BLE001 - recorded, the file is then not used
            state["headers"][u] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        if (i + 1) % 50 == 0:
            log(f"  headers {i + 1}/{len(urls)}")
            save()
    save()
    t_hdr = time.time()
    log(f"  headers done: {len(urls)} read in {t_hdr - t_api:.0f} s")
    plan = cone_plan(build_pointings(state["records"], state["headers"]))
    todo = [k for k in plan if k not in state["cones"]]
    for i, k in enumerate(todo):
        state["cones"][k] = query_cone(*plan[k], log=log)
        if (i + 1) % 25 == 0:
            log(f"  cones {i + 1}/{len(todo)}")
        if (i + 1) % 100 == 0:
            save()
    state["cones"] = {k: state["cones"][k] for k in plan}
    save()
    log(f"  cones done: {len(todo)} queried in {time.time() - t_hdr:.0f} s")
    return state


def save_inputs(folder: Path, key: str, inputs: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{key}.inputs.json.gz"
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(inputs, f, sort_keys=True, separators=(",", ":"))
    return p


def load_inputs(folder: Path, key: str) -> dict:
    """Saved inputs: FOLDER/<key>.inputs.json.gz, or FOLDER itself if it is the .json.gz file (a stored artifact)."""
    path = Path(folder)
    if not str(path).endswith(".json.gz"):
        path = path / f"{key}.inputs.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def limit_counts(rows: list[dict]) -> dict:
    """The shard's contribution to the population limits, small enough to travel in the shard answer (the canonical
    CSV stays with the volunteer): for every band, status with a limit (published, openseti) and star set
    (all-stars, bycatch), the number of distinct stars whose EIRP threshold is <= each value of merge.EIRP_GRID."""
    import merge
    pts = {r["pointing"]: {k: ("" if v is None else str(v)) for k, v in r.items()}
           for r in rows if r["row_type"] == "pointing"}
    stars = {(r["pointing"], str(r["source_id"])): {k: ("" if v is None else str(v)) for k, v in r.items()}
             for r in rows if r["row_type"] == "star"}
    out = {}
    for scope, by_status in merge.limits(pts, stars).items():
        for status, by_set in by_status.items():
            for which, entry in by_set.items():
                if "limits" in entry:
                    out[f"{scope}|{status}|{which}"] = [x["n_stars"] for x in entry["limits"]]
    return dict(sorted(out.items()))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", required=True)
    ap.add_argument("--input", help="folder with <shard>.inputs.json.gz saved by --save-input, or that file itself")
    ap.add_argument("--save-input", help="also save the fetched inputs to this folder")
    ap.add_argument("--out", default="out")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.input:
        inputs = load_inputs(Path(a.input), a.shard)
    else:
        ck = Path(a.save_input or a.out) / f"{a.shard}.partial.json.gz"
        inputs = fetch_shard(shard_names(a.shard), ck)
        if a.save_input:
            save_inputs(Path(a.save_input), a.shard, inputs)
        ck.unlink(missing_ok=True)
    published, events = load_published(), load_events()
    rows, pts, cands = score_shard(inputs["names"], inputs["records"], inputs["headers"], inputs["cones"],
                                   published, events)
    path = Path(a.out) / f"{a.shard}.csv"
    canonical.write_canonical(path, rows, OUT_COLUMNS, id_key="id")
    n_files = sum(len(v["data"]) for v in inputs["records"].values())
    release = DATA_RELEASE + (f" (local inputs {Path(a.input).name}/{a.shard}.inputs.json.gz)" if a.input else "")
    ans = canonical.shard_answer(path, n_files, cands, release, runtime_s=time.time() - t0, packages=("h5py", "numpy"))
    counts = {}
    for r in rows:
        if r["row_type"] == "pointing":
            counts[r.get("status")] = counts.get(r.get("status"), 0) + 1
    stars = [r for r in rows if r["row_type"] == "star"]
    ans["summary"] = {"n_names": len(inputs["names"]),
                      "n_failed_names": sum(1 for v in inputs["records"].values() if v["status"] != 200),
                      "n_files": n_files, "n_headers": len(inputs["headers"]),
                      "n_header_errors": sum(1 for h in inputs["headers"].values() if "error" in h),
                      "n_pointings": len(pts), "n_cones": len(inputs["cones"]), "n_star_rows": len(stars),
                      "n_distinct_stars": len({r["source_id"] for r in stars}),
                      **{f"n_pointings_{k}": v for k, v in sorted(counts.items(), key=lambda kv: str(kv[0]))},
                      "limit_counts": limit_counts(rows)}
    (Path(a.out) / f"{a.shard}.answer.json").write_text(json.dumps(ans, indent=1) + "\n", encoding="utf-8")
    print(f"{a.shard}: {json.dumps(ans['summary'])}, {len(cands)} candidates, digest {ans['digest']}, "
          f"{time.time() - t0:.1f} s")
    if not a.input:
        print("fetch: " + json.dumps(bldata.STATS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
