"""Public-archive access for the solar-lens relay search (stdlib + numpy only).

Every request sends User-Agent "SETICommons-kit" and no personal details, retries on 429/5xx and timeouts, and
adds its bytes to STATS. Archives used (all anonymous):

* VizieR ASU-TSV (CfA mirror first, CDS second): Reyle et al. 2021 10-pc sample; NVSS, FIRST, TGSS ADR1,
  LoTSS DR2 and RACS-low DR1 radio catalogues.
* ESA Gaia archive TAP (gaiadr4.gaia_source): only for build_targets.py.
* CADC TAP (caom2) and the CADC file service (minoc, FITS header and pixel cutouts) for VLASS Quick Look images
  and their rms images.
* MAST catalogs API: Pan-STARRS1 DR2 detection table (one row per single-epoch detection).
* SkyMapper TAP: SkyMapper DR4 per-image photometry (dr4.photometry joined to dr4.images).
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np

UA = "SETICommons-kit"
STATS = {"bytes": 0, "requests": 0, "seconds": 0.0}
VIZIER = ["https://vizier.cfa.harvard.edu/viz-bin/asu-tsv", "https://vizier.cds.unistra.fr/viz-bin/asu-tsv"]
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap/sync"
CADC_TAP = "https://ws.cadc-ccda.hia-iha.nrc-cnrc.gc.ca/argus/sync"
MINOC = "https://ws-cadc.canfar.net/minoc/files/"
MAST_PS1_DET = "https://catalogs.mast.stsci.edu/api/v0.1/panstarrs/dr2/detection.csv"
SKYMAPPER_TAP = "https://api.skymapper.nci.org.au/public/tap/sync"


class ArchiveError(RuntimeError):
    pass


def http(url: str, data: dict | None = None, timeout: float = 300, tries: int = 5) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    last = None
    for k in range(tries):
        t0 = time.time()
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
            STATS["bytes"] += len(b)
            STATS["requests"] += 1
            STATS["seconds"] += time.time() - t0
            return b
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise ArchiveError(f"HTTP {e.code} for {url[:200]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
        time.sleep(min(60, 3 * 2 ** k))
    raise ArchiveError(f"giving up on {url[:200]}: {last}")


# ------------------------------------------------------------------ VizieR

def _parse_asu_tsv(text: str) -> list[dict]:
    lines = [l for l in text.splitlines() if l and not l.startswith("#")]
    if not lines:
        return []
    head = [h.strip() for h in lines[0].split("\t")]
    out = []
    for l in lines[3:]:            # header, units, dashes
        parts = l.split("\t")
        if len(parts) != len(head):
            continue
        out.append({h: p.strip() for h, p in zip(head, parts)})
    return out


def vizier(params: dict) -> list[dict]:
    err = None
    for base in VIZIER:
        try:
            text = http(base + "?" + urllib.parse.urlencode(params), timeout=180, tries=3).decode("utf-8", "replace")
        except ArchiveError as e:
            err = e
            continue
        if "#INFO\tError" in text or "#INFO	Error" in text:
            raise ArchiveError(f"VizieR error for {params.get('-source')}: " +
                               "; ".join(l for l in text.splitlines() if "Error" in l)[:300])
        return _parse_asu_tsv(text)
    raise ArchiveError(f"VizieR unreachable: {err}")


def vizier_table(source: str, columns: list[str], max_rows: int = 100000) -> list[dict]:
    return vizier({"-source": source, "-out": ",".join(columns), "-out.max": str(max_rows)})


def vizier_cone(source: str, ra: float, dec: float, radius_arcsec: float, columns: list[str],
                max_rows: int = 50000) -> list[dict]:
    """Sources within radius of (ra, dec) J2000/ICRS; adds _RAJ2000/_DEJ2000 in decimal degrees."""
    rows = vizier({"-source": source, "-c": f"{ra:.7f} {dec:+.7f}", "-c.rs": f"{radius_arcsec:.1f}",
                   "-out": ",".join(columns), "-out.add": "_RAJ,_DEJ", "-oc.form": "d", "-out.max": str(max_rows)})
    if len(rows) >= max_rows:
        raise ArchiveError(f"{source}: cone hit the row limit {max_rows}")
    return rows


# ------------------------------------------------------------------ TAP services

def tap_csv(url: str, adql: str, maxrec: int | None = None, timeout: float = 600) -> list[dict]:
    data = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
    if maxrec:
        data["MAXREC"] = str(maxrec)
    b = http(url, data, timeout=timeout)
    text = b.decode("utf-8", "replace")
    if text.lstrip().startswith("<?xml") or "QUERY_STATUS" in text[:2000]:
        raise ArchiveError(f"TAP error from {url}: {text[:500]}")
    return list(csv.DictReader(io.StringIO(text)))


def gaia_tap(adql: str) -> list[dict]:
    return tap_csv(GAIA_TAP, adql)


# ------------------------------------------------------------------ VLASS Quick Look images (CADC)

def vlass_images(ra: float, dec: float, radius_deg: float) -> list[dict]:
    """VLASS Quick Look image planes overlapping a circle, with their science and rms file URIs and MJD bounds."""
    adql = ("SELECT p.productID, p.time_bounds_lower, p.time_bounds_upper, a.uri, a.productType "
            "FROM caom2.Observation o JOIN caom2.Plane p ON p.obsID = o.obsID "
            "JOIN caom2.Artifact a ON a.planeID = p.planeID "
            "WHERE o.collection = 'VLASS' AND p.productID LIKE '%.quicklook' "
            f"AND INTERSECTS(CIRCLE('ICRS', {ra:.6f}, {dec:.6f}, {radius_deg:.5f}), p.position_bounds) = 1 "
            "AND a.productType IN ('science', 'noise')")
    rows = tap_csv(CADC_TAP, adql)
    planes = {}
    for r in rows:
        p = planes.setdefault(r["productID"], {"product": r["productID"],
                                               "t0": float(r["time_bounds_lower"]) if r["time_bounds_lower"] else None,
                                               "t1": float(r["time_bounds_upper"]) if r["time_bounds_upper"] else None})
        p["science" if r["productType"] == "science" else "rms"] = r["uri"]
    return [planes[k] for k in sorted(planes) if "science" in planes[k]]


def fits_header(uri: str) -> dict:
    """The primary header of a CADC file (minoc META=true answers with one card per text line)."""
    b = http(MINOC + uri + "?META=true", timeout=120)
    cards = b"".join(line.rstrip(b"\r").ljust(80)[:80] for line in b.split(b"\n") if line.strip())
    return parse_header(cards + b"END".ljust(80))[0]


def fits_cutout(uri: str, x0: int, x1: int, y0: int, y1: int) -> tuple[dict, np.ndarray]:
    """Pixel cutout [x0:x1, y0:y1] (1-based, inclusive, FITS order) of the first two axes. Returns (header, 2-D
    array [y, x])."""
    sub = urllib.parse.quote(f"[{x0}:{x1},{y0}:{y1}]")
    b = http(MINOC + uri + f"?SUB={sub}", timeout=300)
    return read_fits_image(b)


def parse_header(b: bytes) -> tuple[dict, int]:
    """Header cards of the first HDU and the byte offset where its data start."""
    h = {}
    pos = 0
    while pos + 80 <= len(b):
        card = b[pos:pos + 80].decode("ascii", "replace")
        pos += 80
        key = card[:8].strip()
        if key == "END":
            break
        if card[8:10] == "= ":
            val = card[10:].split("/")[0].strip() if not card[10:].strip().startswith("'") else card[10:].strip()
            if val.startswith("'"):
                val = val[1:].split("'")[0].strip()
            else:
                try:
                    val = float(val) if any(c in val for c in ".EeD") else int(val)
                except ValueError:
                    val = {"T": True, "F": False}.get(val, val)
            h[key] = val
    data_start = ((pos + 2879) // 2880) * 2880
    return h, data_start


def read_fits_image(b: bytes) -> tuple[dict, np.ndarray]:
    h, start = parse_header(b)
    nx, ny = int(h["NAXIS1"]), int(h["NAXIS2"])
    dtype = {-32: ">f4", -64: ">f8", 16: ">i2", 32: ">i4"}[int(h["BITPIX"])]
    n = nx * ny
    arr = np.frombuffer(b, dtype=dtype, count=n, offset=start).astype(np.float64).reshape(ny, nx)
    if "BSCALE" in h or "BZERO" in h:
        arr = arr * float(h.get("BSCALE", 1.0)) + float(h.get("BZERO", 0.0))
    return h, arr


class SinWCS:
    """Celestial WCS for SIN (and TAN) projections with CDELT/PC or CD matrices, axes 1-2 only."""

    def __init__(self, h: dict):
        self.crpix = np.array([float(h["CRPIX1"]), float(h["CRPIX2"])])
        self.crval = np.radians([float(h["CRVAL1"]), float(h["CRVAL2"])])
        if "CD1_1" in h:
            cd = np.array([[h.get("CD1_1", 0.0), h.get("CD1_2", 0.0)], [h.get("CD2_1", 0.0), h.get("CD2_2", 0.0)]], float)
        else:
            pc = np.array([[h.get("PC1_1", 1.0), h.get("PC1_2", 0.0)], [h.get("PC2_1", 0.0), h.get("PC2_2", 1.0)]], float)
            cd = pc * np.array([[float(h["CDELT1"])], [float(h["CDELT2"])]])
        self.cd = np.radians(cd)
        self.icd = np.linalg.inv(self.cd)
        self.proj = str(h.get("CTYPE1", "RA---SIN"))[-3:]
        if self.proj not in ("SIN", "TAN"):
            raise ValueError(f"projection {self.proj} not supported")
        self.pixscale_arcsec = float(np.degrees(np.sqrt(abs(np.linalg.det(self.cd)))) * 3600)

    def world_to_pix(self, ra, dec):
        """0-based (x, y) pixel coordinates (numpy order: data[y, x])."""
        a, d = np.radians(np.asarray(ra, float)), np.radians(np.asarray(dec, float))
        a0, d0 = self.crval
        c = np.sin(d) * np.sin(d0) + np.cos(d) * np.cos(d0) * np.cos(a - a0)
        X = np.cos(d) * np.sin(a - a0)
        Y = np.sin(d) * np.cos(d0) - np.cos(d) * np.sin(d0) * np.cos(a - a0)
        if self.proj == "TAN":
            X, Y = X / c, Y / c
        # intermediate world coordinates (x east, y north); CD (with CDELT1 < 0) maps pixel offsets to them
        xy = np.einsum("ij,...j->...i", self.icd, np.stack([X, Y], axis=-1))
        return xy[..., 0] + self.crpix[0] - 1.0, xy[..., 1] + self.crpix[1] - 1.0

    def pix_to_world(self, x, y):
        """Inverse of world_to_pix (0-based pixels) -> (ra, dec) degrees."""
        p = np.stack([np.asarray(x, float) - self.crpix[0] + 1.0, np.asarray(y, float) - self.crpix[1] + 1.0], -1)
        X, Y = np.moveaxis(np.einsum("ij,...j->...i", self.cd, p), -1, 0)
        a0, d0 = self.crval
        if self.proj == "SIN":
            cz = np.sqrt(np.clip(1.0 - X * X - Y * Y, 0.0, 1.0))
            dec = np.arcsin(cz * np.sin(d0) + Y * np.cos(d0))
            ra = a0 + np.arctan2(X, cz * np.cos(d0) - Y * np.sin(d0))
        else:
            dec = np.arcsin((np.sin(d0) + Y * np.cos(d0)) / np.sqrt(1.0 + X * X + Y * Y))
            ra = a0 + np.arctan2(X, np.cos(d0) - Y * np.sin(d0))
        return np.degrees(ra) % 360.0, np.degrees(dec)


# ------------------------------------------------------------------ optical single-epoch detections

PS1_COLUMNS = ["objID", "detectID", "ra", "dec", "obsTime", "filterID", "psfFlux", "psfFluxErr", "psfQfPerfect",
               "infoFlag", "infoFlag2"]
PS1_FILTERS = {1: "g", 2: "r", 3: "i", 4: "z", 5: "y"}


def ps1_detections(ra: float, dec: float, radius_deg: float) -> list[dict]:
    q = {"ra": f"{ra:.6f}", "dec": f"{dec:.6f}", "radius": f"{radius_deg:.5f}",
         "columns": "[" + ",".join(PS1_COLUMNS) + "]", "pagesize": "2000000"}
    text = http(MAST_PS1_DET + "?" + urllib.parse.urlencode(q), timeout=900).decode("utf-8", "replace")
    if not text.startswith("objID"):
        raise ArchiveError("MAST PS1 detection query failed: " + text[:300])
    return list(csv.DictReader(io.StringIO(text)))


def skymapper_detections(ra: float, dec: float, radius_deg: float) -> list[dict]:
    adql = ("SELECT p.image_id, p.ra_img, p.decl_img, p.filter, p.mag_psf, p.e_mag_psf, p.flags, p.object_id, "
            "i.date FROM dr4.photometry AS p JOIN dr4.images AS i ON i.image_id = p.image_id "
            f"WHERE 1 = CONTAINS(POINT('ICRS', p.ra_img, p.decl_img), CIRCLE('ICRS', {ra:.6f}, {dec:.6f}, {radius_deg:.5f}))")
    return tap_csv(SKYMAPPER_TAP, adql, maxrec=3000000, timeout=900)


def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)
