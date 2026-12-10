"""Data access for the infrared waste-heat census: Gaia DR4 (ESA TAP) and AllWISE / 2MASS (IRSA TAP).

One shard is one nested HEALPix level-4 pixel of the Gaia source_id (kit key "hpx4-<pixel>", 3072 shards). For
that pixel the pipeline sends five small queries, all to public TAP services, and nothing else:

1. Gaia DR4 (asynchronous job): the sample, gaiadr4.gaia_source with parallax > 3.3333 mas (300 pc),
   parallax_over_error > 10 and unreliable_astrometry = 'false', in the pixel's source_id range.
2. IRSA Gaia DR3 (gaia_dr3_source), neighbours of the sample stars within 12 arcsec that are at most 4 mag
   fainter in G (blends in the WISE beams). Gaia DR3 at IRSA, not DR4 at ESA: the same self-join on the ESA
   archive ran past the 60 s limit of anonymous jobs (2026-12-09), and IRSA answers an upload join in seconds.
3. IRSA AllWISE (allwise_p3as_psd), positional match of the sample propagated to the AllWISE epoch (upload).
4. IRSA 2MASS (fp_psc), positional match of the sample propagated to the 2MASS epoch (upload).
5. IRSA AllWISE source counts by W3 and W4 magnitude in a cone around the shard (chance-alignment budget).

Every query is a fixed function of the shard key and of the rows returned by query 1, so a shard is
reproducible as long as the archives serve the same tables. Only the query text and the generic User-Agent
"SETICommons-kit" are sent.
"""
from __future__ import annotations

import csv
import io
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from opensetikit import USER_AGENT, sky

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
IRSA_TAP = "https://irsa.ipac.caltech.edu/TAP"
LEVEL = 4                                  # HEALPix level of a shard: 3072 shards of 13.4 deg^2
KEY_RE = re.compile(r"^hpx4-(\d{1,4})$")

# Epochs (Julian years) the Gaia positions are propagated to before matching.
EPOCH_GAIA = 2017.5                        # gaiadr4.gaia_source.ref_epoch
EPOCH_ALLWISE = 2010.5589                  # MJD 55400, mid-point of the AllWISE cryogenic + post-cryo coverage
EPOCH_DR3 = 2016.0                         # gaia_dr3_source.ref_epoch (neighbour search at IRSA)
EPOCH_2MASS = 1999.3                       # 2MASS survey mid-point (1997-2001); per-source jdate is used after match


class Counter:
    """Bytes downloaded and uploaded and requests made, for the per-shard cost report."""
    nbytes = 0
    upbytes = 0
    ncalls = 0

    @classmethod
    def reset(cls):
        cls.nbytes, cls.upbytes, cls.ncalls = 0, 0, 0


def parse_key(key: str) -> dict:
    m = KEY_RE.match(key)
    if not m:
        raise ValueError(f"shard key {key!r} is not of the form hpx4-<pixel>")
    pix = int(m.group(1))
    lo, hi = sky.source_id_range(LEVEL, pix)
    return {"key": key, "level": LEVEL, "pixel": pix, "source_id_min": lo, "source_id_max": hi}


def all_keys() -> list[str]:
    return [sky.shard_key(LEVEL, p) for p in range(sky.n_pixels(LEVEL))]


# ------------------------------------------------------------------ HTTP

def _open(req, timeout):
    Counter.upbytes += len(req.data or b"")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    Counter.nbytes += len(data)
    Counter.ncalls += 1
    return data


def _request(url: str, data: bytes | None = None, headers: dict | None = None, timeout: float = 300,
             retries: int = 6) -> bytes:
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        try:
            return _open(urllib.request.Request(url, data=data, headers=h), timeout)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            body = e.read()[:2000].decode("utf-8", "replace")
            raise RuntimeError(f"HTTP {e.code} from {url}: {' '.join(re.sub('<[^>]+>', ' ', body).split())[:400]}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")


def _csv_rows(text: str, url: str) -> list[dict]:
    if text.lstrip().startswith("<"):   # a VOTable error document instead of CSV
        msg = re.findall(r'<INFO name="QUERY_STATUS" value="ERROR">(.*?)</INFO>', text, re.S)
        raise RuntimeError(f"TAP error from {url}: {(msg[0] if msg else text[:400]).strip()[:400]}")
    return list(csv.DictReader(io.StringIO(text)))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def gaia_async(adql: str, timeout: float = 1800) -> list[dict]:
    """ADQL as an asynchronous job on the Gaia archive (its synchronous queue is often full)."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    loc = None
    for attempt in range(8):
        req = urllib.request.Request(GAIA_TAP + "/async", data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
                loc = r.headers.get("Location") or r.geturl()
            break
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303):
                loc = e.headers.get("Location")
                break
            if e.code in (429, 500, 502, 503, 504) and attempt < 7:
                time.sleep(15 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < 7:
                time.sleep(15 * (attempt + 1))
                continue
            raise
    if not loc:
        raise RuntimeError("Gaia TAP async job was not created")
    t0, wait = time.time(), 2.0
    while True:
        phase = _request(loc + "/phase", timeout=60).decode().strip()
        if phase == "COMPLETED":
            break
        if phase in ("ERROR", "ABORTED"):
            xml = _request(loc, timeout=60).decode("utf-8", "replace")
            msg = re.findall(r"<uws:message><!\[CDATA\[(.*?)\]\]>", xml, re.S) or re.findall(r"<uws:message>(.*?)</uws:message>", xml, re.S)
            raise RuntimeError(f"Gaia TAP job {phase}: {(msg[0] if msg else xml)[:400]}")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"Gaia TAP job still {phase} after {timeout} s: {loc}")
        time.sleep(wait)
        wait = min(wait * 1.5, 15)
    return _csv_rows(_request(loc + "/results/result", timeout=600).decode("utf-8"), GAIA_TAP)


def irsa_sync(adql: str, upload: list[dict] | None = None, upload_fields=None, timeout: float = 600) -> list[dict]:
    """ADQL on IRSA's synchronous TAP endpoint, optionally with one uploaded table TAP_UPLOAD.t."""
    url = IRSA_TAP + "/sync"
    fields = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
    if upload is None:
        return _csv_rows(_request(url, urllib.parse.urlencode(fields).encode(), timeout=timeout).decode("utf-8"), url)
    fields["UPLOAD"] = "t,param:t"
    boundary = "----SETICommons" + uuid.UUID(int=0x5E7C).hex   # fixed: requests are identical run to run
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n')
    vot = votable(upload, upload_fields)
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="t"; filename="t.xml"\r\n'
                 f'Content-Type: application/x-votable+xml\r\n\r\n{vot}\r\n')
    parts.append(f"--{boundary}--\r\n")
    body = "".join(parts).encode("utf-8")
    text = _request(url, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout).decode("utf-8")
    return _csv_rows(text, url)


def votable(rows: list[dict], fields: list[tuple[str, str]]) -> str:
    """A minimal VOTable 1.3 (TABLEDATA) for TAP upload. fields: [(name, 'long'|'double'), ...]."""
    head = "".join(f'<FIELD name="{n}" datatype="{t}"/>' for n, t in fields)
    body = []
    for r in rows:
        cells = []
        for n, t in fields:
            v = r[n]
            cells.append(f"<TD>{int(v)}</TD>" if t == "long" else f"<TD>{float(v):.9f}</TD>")
        body.append("<TR>" + "".join(cells) + "</TR>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<VOTABLE version="1.3" xmlns="http://www.ivoa.net/xml/VOTable/v1.3">'
            f'<RESOURCE type="results"><TABLE name="t">{head}<DATA><TABLEDATA>{"".join(body)}</TABLEDATA></DATA>'
            "</TABLE></RESOURCE></VOTABLE>")


# ------------------------------------------------------------------ astrometry

def propagate(ra: float, dec: float, pmra: float, pmdec: float, dt: float) -> tuple[float, float]:
    """Linear proper-motion propagation over dt years (pmra includes cos dec, mas/yr). Accurate to well under
    0.1 arcsec for |pm| < 5 arcsec/yr and |dt| < 20 yr away from the poles, which is enough for 2-3 arcsec matches."""
    cosd = max(math.cos(math.radians(dec)), 1e-6)
    d = dec + pmdec * dt / 3.6e6
    r = (ra + pmra * dt / 3.6e6 / cosd) % 360.0
    if d > 90.0:
        d, r = 180.0 - d, (r + 180.0) % 360.0
    elif d < -90.0:
        d, r = -180.0 - d, (r + 180.0) % 360.0
    return r, d


def sep_arcsec(ra1, dec1, ra2, dec2) -> float:
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    s = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(s)))) * 3600.0


def centre(rows: list[dict]) -> tuple[float, float, float]:
    """(ra, dec, radius) of a cone around the sample: mean unit vector, radius to the farthest star (deg)."""
    x = y = z = 0.0
    pts = []
    for r in rows:
        a, d = math.radians(float(r["ra"])), math.radians(float(r["dec"]))
        pts.append((float(r["ra"]), float(r["dec"])))
        x += math.cos(d) * math.cos(a)
        y += math.cos(d) * math.sin(a)
        z += math.sin(d)
    n = math.sqrt(x * x + y * y + z * z) or 1.0
    ra = math.degrees(math.atan2(y, x)) % 360.0
    dec = math.degrees(math.asin(max(-1.0, min(1.0, z / n))))
    rad = max((sep_arcsec(ra, dec, a, d) / 3600.0 for a, d in pts), default=0.0)
    return ra, dec, rad


__all__ = ["GAIA_TAP", "IRSA_TAP", "LEVEL", "parse_key", "all_keys", "gaia_async", "irsa_sync", "votable",
           "propagate", "sep_arcsec", "centre", "Counter", "EPOCH_GAIA", "EPOCH_DR3", "EPOCH_ALLWISE", "EPOCH_2MASS"]
