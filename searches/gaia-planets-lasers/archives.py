"""Data access for the Gaia planet-candidate laser search: Gaia DR4 TAP and the ESO archive (TAP and file portal).

* Gaia DR4 TAP (https://gea.esac.esa.int/tap-server/tap): asynchronous jobs, because the synchronous queue is
  often full. gaiadr4.gaia_exoplanet_candidates, gaia_source, nss_two_body_orbit and nss_masses are TAP tables.
* ESO archive TAP (https://archive.eso.org/tap_obs, table ivoa.ObsCore): the list of public HARPS and ESPRESSO
  1-D spectra (phase-3 ADP products) with positions, times and S/N.
* ESO file portal (https://dataportal.eso.org/dataportal_new/file/<dp_id>): one public FITS file per spectrum,
  anonymous download, no HTTP range support (checked 2026-12-09). A HARPS 1-D spectrum is about 5.3 MB, an
  ESPRESSO one about 4.5 MB.

The FITS reader below is pure numpy (no astropy): an ADP spectrum is a primary header plus one binary-table
extension with a single row holding the WAVE, FLUX and ERR arrays.
"""
from __future__ import annotations

import csv
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

from opensetikit import USER_AGENT

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
ESO_TAP = "https://archive.eso.org/tap_obs"
ESO_FILE = "https://dataportal.eso.org/dataportal_new/file/"
DP_ID = re.compile(r"^ADP\.\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}$")


# ------------------------------------------------------------------ HTTP

def http_get(url: str, data: bytes | None = None, timeout: float = 300, retries: int = 6) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            raise
    raise AssertionError("unreachable")


# ------------------------------------------------------------------ TAP

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def tap_async(adql: str, url: str = GAIA_TAP, timeout: float = 900) -> list[dict]:
    """Run ADQL as an asynchronous TAP job and return the rows (dicts of strings)."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    loc = None
    for attempt in range(6):
        req = urllib.request.Request(url + "/async", data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
                loc = r.headers.get("Location") or r.geturl()
            break
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303):
                loc = e.headers.get("Location")
                break
            if e.code in (500, 502, 503, 504) and attempt < 5:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    if not loc:
        raise RuntimeError("TAP async job was not created")
    t0, wait = time.time(), 2.0
    while True:
        phase = http_get(loc + "/phase", timeout=60).decode().strip()
        if phase == "COMPLETED":
            break
        if phase in ("ERROR", "ABORTED"):
            raise RuntimeError(f"TAP job {phase}: {http_get(loc, timeout=60).decode('utf-8', 'replace')[:600]}")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"TAP job still {phase} after {timeout} s: {loc}")
        time.sleep(wait)
        wait = min(wait * 1.5, 20)
    text = http_get(loc + "/results/result", timeout=900).decode("utf-8")
    csv.field_size_limit(1 << 24)
    return list(csv.DictReader(io.StringIO(text)))


def tap_sync(adql: str, url: str = ESO_TAP, maxrec: int = 2_000_000, timeout: float = 1800) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "MAXREC": str(maxrec),
                                   "QUERY": adql}).encode()
    text = http_get(url.rstrip("/") + "/sync", data=data, timeout=timeout).decode("utf-8")
    if text.lstrip().startswith("<"):
        raise RuntimeError(f"TAP error: {text[:400]}")
    return list(csv.DictReader(io.StringIO(text)))


# ------------------------------------------------------------------ ESO spectra

def eso_url(dp_id: str) -> str:
    if not DP_ID.match(dp_id):
        raise ValueError(f"not an ESO ADP identifier: {dp_id!r}")
    return ESO_FILE + dp_id


def cache_name(dp_id: str) -> str:
    """File name of a saved spectrum (':' is not allowed in Windows file names)."""
    return dp_id.replace(":", "_") + ".fits"


def fetch_spectrum(dp_id: str, cache: Path | None = None) -> bytes:
    """The FITS bytes of one ESO ADP spectrum (from cache/<dp_id>.fits if present, else downloaded and, when a
    cache folder is given, stored there)."""
    if cache is not None:
        p = Path(cache) / cache_name(dp_id)
        if p.is_file():
            return p.read_bytes()
    b = http_get(eso_url(dp_id), timeout=600)
    if not b.startswith(b"SIMPLE  ="):
        raise RuntimeError(f"{dp_id}: the portal did not return a FITS file ({b[:80]!r})")
    if cache is not None:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(b)
        tmp.replace(p)
    return b


def _cards(b: bytes, start: int) -> tuple[dict, int]:
    """Parse one FITS header from offset start; returns (cards, offset of the data)."""
    h, i = {}, start
    while True:
        if i + 80 > len(b):
            raise ValueError("truncated FITS header")
        c = b[i:i + 80].decode("ascii", "replace")
        i += 80
        key = c[:8].strip()
        if key == "END":
            break
        if c.startswith("HIERARCH "):
            k, _, v = c[9:].partition("=")
            key = k.strip()
        elif c[8:10] == "= ":
            v = c[10:]
        else:
            continue
        v = v.split(" /")[0].strip() if not v.strip().startswith("'") else v.strip()
        if v.startswith("'"):
            v = v[1:].split("'")[0].rstrip()
        else:
            try:
                v = float(v) if any(ch in v for ch in ".EeD") else int(v)
            except ValueError:
                v = {"T": True, "F": False}.get(v, v)
        h.setdefault(key, v)
    return h, ((i + 2879) // 2880) * 2880


_TFORM = {"D": ">f8", "E": ">f4", "J": ">i4", "I": ">i2", "K": ">i8"}


def read_adp(b: bytes) -> dict:
    """WAVE (Angstrom), FLUX, ERR and the header of an ESO ADP 1-D spectrum (binary table, one row)."""
    h0, off = _cards(b, 0)
    if h0.get("NAXIS", 0) != 0:
        off += int(np.prod([h0[f"NAXIS{k}"] for k in range(1, h0["NAXIS"] + 1)]) * abs(h0["BITPIX"]) // 8)
        off = ((off + 2879) // 2880) * 2880
    h1, off = _cards(b, off)
    if h1.get("XTENSION") != "BINTABLE":
        raise ValueError("no binary table extension")
    cols, pos = {}, off
    for k in range(1, int(h1["TFIELDS"]) + 1):
        form = str(h1[f"TFORM{k}"]).strip()
        m = re.match(r"^(\d*)([A-Z])$", form)
        n, t = int(m.group(1) or 1), m.group(2)
        dt = np.dtype(_TFORM[t])
        cols[str(h1[f"TTYPE{k}"]).strip().upper()] = np.frombuffer(b, dtype=dt, count=n, offset=pos)
        pos += n * dt.itemsize
    return {"header": {**h0, **h1}, "wave": cols["WAVE"].astype(float), "flux": cols["FLUX"].astype(np.float32),
            "err": cols.get("ERR", np.full(len(cols["FLUX"]), np.nan)).astype(np.float32)}


def header_bjd_berv(h: dict) -> tuple[float | None, float | None]:
    """Barycentric Julian date and Earth's barycentric radial velocity (km/s) from a HARPS or ESPRESSO header."""
    bjd = h.get("ESO DRS BJD", h.get("ESO QC BJD"))
    berv = h.get("ESO DRS BERV", h.get("ESO QC BERV"))
    try:
        return float(bjd), float(berv)
    except (TypeError, ValueError):
        return None, None


__all__ = ["GAIA_TAP", "ESO_TAP", "ESO_FILE", "tap_async", "tap_sync", "eso_url", "fetch_spectrum", "read_adp",
           "header_bjd_berv", "http_get", "cache_name"]
