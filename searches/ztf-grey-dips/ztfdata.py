"""Data access for the ZTF grey-dip search: shards, ZTF DR24 bulk light curves, the Gaia DR4 star list, and the
per-star IRSA API (kept as a fallback and debugging tool).

Shards (the search). IRSA serves ZTF DR24 light curves as Parquet files, one per field, CCD, quadrant and filter
(https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/<0|1>/fieldFFFFFF/ztf_FFFFFF_<zg|zr|zi>_cCC_qQ_dr24.parquet;
fields below 1000 are under 0/, the others under 1/; checksum.md5 lists every file with its MD5). A shard is one
field and CCD with its g and r files of all four quadrants, key "ztfFFFFFF-cCC". If that unit held more than
SPLIT_MB of g + r data in the IRSA listing of 2026-12-07, it is split into its quadrants, keys "ztfFFFFFF-cCC-qQ".
The key list is frozen in plan.json (bulk_shard_keys builds it). A shard reads its files from IRSA, caches them
under cache/lc_dr24/ and checks each against checksum.md5.

Objects. Each Parquet row is one ZTF object (objectid) in one filter, with list columns hmjd, mag, magerr,
catflags. g and r objects of the same star have different objectids: they are paired by position (mutual nearest
neighbours within GR_PAIR_ARCSEC). Pairs and unpaired objects are then matched to the Gaia DR4 sample within
MATCH_ARCSEC of the Gaia position moved to ZTF_EPOCH.

Star list. One pinned ADQL query on gaiadr4.gaia_source per shard (search.sample_adql_circle): the sample cuts
inside a circle that covers every ZTF object of the shard (centre and radius rounded and written into the query).

Per-star API (--source api, debugging only). One call per star to the IRSA ZTF light-curve API
(https://irsa.ipac.caltech.edu/cgi-bin/ZTF/nph_light_curves, COLLECTION pinned) for sky-pixel keys "hpx6-<pixel>",
whose sample is the Gaia source_id range of the pixel. Raw answers are cached per source_id.

Requests carry only the query and the generic User-Agent "SETICommons-kit".
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from opensetikit import USER_AGENT, sky

IRSA_LC = "https://irsa.ipac.caltech.edu/cgi-bin/ZTF/nph_light_curves"
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
COLLECTION = "ztf_dr24"          # pinned ZTF data release (the newest the API served on 2026-12-07)
LEVEL = 6                        # HEALPix level of a shard
DEC_PIXEL_MIN = -31.0            # a pixel is a shard if its centre has Dec >= this (ZTF reaches Dec ~ -31)
GAIA_EPOCH = 2017.5              # gaiadr4.gaia_source.ref_epoch
ZTF_EPOCH = 2021.5               # middle of the ZTF DR24 time span (2018-03 to ~2025); positions moved here
QUERY_RADIUS_ARCSEC = 2.0        # cone sent to IRSA
MATCH_ARCSEC = 1.2               # a ZTF object (or g/r pair) belongs to the Gaia star if it is this close
GR_PAIR_ARCSEC = 1.0             # g and r objects of one shard are the same star if mutual nearest within this
BULK = "https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/"
SPLIT_MB = 1000.0                # a field/CCD unit above this g + r volume is split into its four quadrants
BATCH_ROWS = 4096                # objects per streamed batch when light curves are read
PIECE_MB = 8                     # large bulk files are read as parallel HTTP range requests of this size
EXPO_GAP_S = 20.0                # epochs of one filter closer than this (in hmjd) belong to one exposure
FILTERS = {1: 0, 2: 1}           # bulk filterid (1 = zg, 2 = zr) to band index (0 = g, 1 = r); zi is not used
_BULK_KEY = re.compile(r"^ztf(\d{6})-c(\d{2})(?:-q([1-4]))?$")
_BULK_PATH = re.compile(r"^\./(\d)/field(\d{6})/ztf_(\d{6})_(z[gri])_c(\d{2})_q([1-4])_dr24\.parquet$")
_KEY = re.compile(r"^hpx6-(\d+)$")

LC_FIELDS = ["oid", "expid", "mjd", "mag", "magerr", "catflags", "filtercode", "ra", "dec", "chi", "sharp",
             "field", "ccdid", "qid", "limitmag", "magzprms", "airmass", "programid"]


# ------------------------------------------------------------------ nested HEALPix geometry (numpy only)

def _spread(v: int) -> int:
    """Interleave the bits of v with zeros (bit i -> bit 2i)."""
    out = 0
    for i in range(32):
        out |= ((v >> i) & 1) << (2 * i)
    return out


def _compress(v: int) -> int:
    """Inverse of _spread: take the even bits."""
    out = 0
    for i in range(32):
        out |= ((v >> (2 * i)) & 1) << i
    return out


def ang2pix_nest(level: int, ra_deg: float, dec_deg: float) -> int:
    """Nested HEALPix pixel (ICRS ra, dec in degrees), the standard algorithm of Gorski et al. (2005)."""
    nside = 1 << level
    z = math.sin(math.radians(dec_deg))
    za = abs(z)
    tt = (math.radians(ra_deg) % (2 * math.pi)) / (math.pi / 2)
    if za <= 2.0 / 3.0:
        t1, t2 = nside * (0.5 + tt), nside * z * 0.75
        jp, jm = int(t1 - t2), int(t1 + t2)
        ifp, ifm = jp // nside, jm // nside
        face = (ifp | 4) if ifp == ifm else (ifp if ifp < ifm else ifm + 8)
        ix, iy = jm & (nside - 1), nside - (jp & (nside - 1)) - 1
    else:
        ntt = min(3, int(tt))
        tp = tt - ntt
        tmp = nside * math.sqrt(3 * (1 - za))
        jp, jm = min(int(tp * tmp), nside - 1), min(int((1 - tp) * tmp), nside - 1)
        if z >= 0:
            face, ix, iy = ntt, nside - jm - 1, nside - jp - 1
        else:
            face, ix, iy = ntt + 8, jp, jm
    return face * nside * nside + _spread(ix) + (_spread(iy) << 1)


_JRLL = (2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4)
_JPLL = (1, 3, 5, 7, 0, 2, 4, 6, 1, 3, 5, 7)


def pix2ang_nest(level: int, pixel: int) -> tuple[float, float]:
    """(ra, dec) in degrees of the centre of a nested HEALPix pixel."""
    nside = 1 << level
    npface = nside * nside
    face, ipf = divmod(int(pixel), npface)
    ix, iy = _compress(ipf), _compress(ipf >> 1)
    jr = _JRLL[face] * nside - ix - iy - 1
    if jr < nside:
        nr, z, kshift = jr, 1 - jr * jr / (3.0 * npface), 0
    elif jr > 3 * nside:
        nr = 4 * nside - jr
        z, kshift = -1 + nr * nr / (3.0 * npface), 0
    else:
        nr, z, kshift = nside, (2 * nside - jr) * 2.0 / (3.0 * nside), (jr - nside) & 1
    jp = (_JPLL[face] * nr + ix - iy + 1 + kshift) // 2
    if jp > 4 * nside:
        jp -= 4 * nside
    if jp < 1:
        jp += 4 * nside
    phi = (jp - (kshift + 1) * 0.5) * (math.pi / 2 / nr)
    return math.degrees(phi) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, z))))


def footprint_pixels(level: int = LEVEL, dec_min: float = DEC_PIXEL_MIN) -> list[int]:
    """Level-`level` pixels whose centre is at Dec >= dec_min (the shards of the search), ascending."""
    return [p for p in range(sky.n_pixels(level)) if pix2ang_nest(level, p)[1] >= dec_min]


def parse_key(key: str) -> dict:
    """Spec of a shard key 'hpx6-<pixel>': level, pixel, source_id range and pixel centre."""
    m = _KEY.match(key)
    if not m:
        raise ValueError(f"not a ZTF grey-dip shard key: {key!r} (expected hpx6-<pixel>)")
    spec = sky.parse_key(key)
    if spec is None or not 0 <= spec["pixel"] < sky.n_pixels(LEVEL):
        raise ValueError(f"pixel out of range in {key!r}")
    ra, dec = pix2ang_nest(LEVEL, spec["pixel"])
    return {**spec, "ra_centre": ra, "dec_centre": dec}


# ------------------------------------------------------------------ Gaia star list (TAP)

def tap_query(adql: str, timeout: float = 600, retries: int = 6) -> list[dict]:
    """Synchronous TAP query with retries on busy answers (502/503/504); rows as dicts of strings."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}).encode()
    for attempt in range(retries + 1):
        req = urllib.request.Request(GAIA_TAP + "/sync", data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8")
            return list(csv.DictReader(io.StringIO(text)))
        except urllib.error.HTTPError as e:
            if e.code in (500, 502, 503, 504) and attempt < retries:
                time.sleep(10 * (attempt + 1))
                continue
            raise RuntimeError(f"TAP query failed with HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")


# ------------------------------------------------------------------ ZTF light curves (IRSA API)

def propagate(ra: float, dec: float, pmra: float | None, pmdec: float | None,
              to_epoch: float = ZTF_EPOCH, from_epoch: float = GAIA_EPOCH) -> tuple[float, float]:
    """Linear proper-motion propagation (pmra includes cos dec, mas/yr); enough for a 1.2 arcsec match."""
    if pmra is None or pmdec is None:
        return ra, dec
    dt = to_epoch - from_epoch
    ddec = pmdec * dt / 3.6e6
    dra = pmra * dt / 3.6e6 / max(math.cos(math.radians(dec)), 1e-6)
    return (ra + dra) % 360.0, max(-90.0, min(90.0, dec + ddec))


def lc_url(ra: float, dec: float) -> str:
    q = {"POS": f"CIRCLE {ra:.7f} {dec:.7f} {QUERY_RADIUS_ARCSEC / 3600:.7f}", "BANDNAME": "g,r",
         "FORMAT": "csv", "COLLECTION": COLLECTION}
    return IRSA_LC + "?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def _http_get(url: str, timeout: float = 180, retries: int = 6) -> bytes:
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"IRSA light-curve API: HTTP {e.code} for {url}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")


def cache_path(cache: Path, source_id: int) -> Path:
    return Path(cache) / COLLECTION / f"{int(source_id)}.csv.gz"


def fetch_raw(source_id: int, ra: float, dec: float, cache: Path | None, offline: bool = False) -> str:
    """Raw CSV answer of the API for one star, from the cache if present (written there after a fetch)."""
    p = cache_path(cache, source_id) if cache else None
    if p is not None and p.exists():
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            return f.read()
    if offline:
        raise FileNotFoundError(f"no cached ZTF light curve for {source_id} at {p}")
    text = _http_get(lc_url(ra, dec)).decode("utf-8")
    if text.lstrip().startswith("<"):    # the API answers errors as VOTable XML
        raise RuntimeError(f"IRSA light-curve API refused the query for {source_id}: {text[:300]}")
    if not text.startswith("oid,"):
        raise RuntimeError(f"unexpected IRSA answer for {source_id}: {text[:200]}")
    if p is not None:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with gzip.GzipFile(tmp, "wb", mtime=0) as f:      # mtime=0: the cache file is byte-reproducible
            f.write(text.encode("utf-8"))
        os.replace(tmp, p)
    return text


def fetch_many(stars: list[dict], cache: Path | None, offline: bool = False, threads: int = 4,
               progress: bool = True) -> dict[int, str]:
    """{source_id: raw CSV} for sample rows with source_id, query_ra, query_dec. At most `threads` requests at
    once (IRSA is a shared public service: keep this small)."""
    out: dict[int, str] = {}
    todo = [(int(s["source_id"]), float(s["query_ra"]), float(s["query_dec"])) for s in stars]

    def one(x):
        return x[0], fetch_raw(x[0], x[1], x[2], cache, offline)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
        for i, (sid, text) in enumerate(ex.map(one, todo)):
            out[sid] = text
            if progress and (i + 1) % 50 == 0:
                print(f"  ZTF light curves: {i + 1}/{len(todo)} ({time.time() - t0:.0f} s)", flush=True)
    return out


def _int(v) -> int:
    """Integers as the API writes them: decimal, or hexadecimal with 0x (ccdid, qid); empty -> -1."""
    v = (v or "").strip()
    if not v:
        return -1
    return int(v, 16) if v.lower().startswith("0x") else int(v)


def parse_lc(text: str) -> dict:
    """Columns of an API answer as numpy arrays (LC_FIELDS only). Empty answers give empty arrays."""
    rd = csv.DictReader(io.StringIO(text))
    rows = list(rd)
    out = {}
    for c in LC_FIELDS:
        vals = [r.get(c, "") for r in rows]
        if c == "filtercode":
            out[c] = np.array(vals, dtype="<U2")
        elif c in ("oid", "expid", "catflags", "field", "ccdid", "qid", "programid"):
            out[c] = np.array([_int(v) for v in vals], dtype=np.int64)
        else:
            out[c] = np.array([float(v) if v not in ("", None) else np.nan for v in vals], dtype=float)
    return out


# ------------------------------------------------------------------ bulk Parquet light curves (the search)

def parse_bulk_key(key: str) -> dict:
    """{'field', 'ccd', 'quadrant' (None for a whole CCD)} of a bulk shard key such as 'ztf000626-c12'."""
    m = _BULK_KEY.match(key)
    if not m:
        raise ValueError(f"not a ZTF bulk shard key: {key!r} (expected ztfFFFFFF-cCC or ztfFFFFFF-cCC-qQ)")
    field, ccd = int(m.group(1)), int(m.group(2))
    if not 1 <= ccd <= 16:
        raise ValueError(f"CCD out of range in {key!r}")
    return {"field": field, "ccd": ccd, "quadrant": int(m.group(3)) if m.group(3) else None}


def parse_checksums(text: str) -> dict[str, str]:
    """{relative path (0/field000626/ztf_...parquet): md5} from IRSA's checksum.md5."""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and _BULK_PATH.match(parts[1]):
            out[parts[1][2:]] = parts[0].lower()
    return out


def load_inventory(cache: Path | None, offline: bool = False) -> dict[str, str]:
    """The DR24 file inventory (checksum.md5, 15 MB), cached as cache/lc_dr24/checksum.md5."""
    p = Path(cache) / "lc_dr24" / "checksum.md5" if cache else None
    if p is not None and p.exists():
        return parse_checksums(p.read_text(encoding="utf-8"))
    if offline:
        raise FileNotFoundError(f"no cached DR24 checksum list at {p}")
    if p is None:
        return parse_checksums(_http_get(BULK + "checksum.md5", timeout=600).decode("utf-8"))
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    _download(BULK + "checksum.md5", tmp, threading.BoundedSemaphore(6))   # 15.8 MB, in parallel pieces
    os.replace(tmp, p)
    return parse_checksums(p.read_text(encoding="utf-8"))


def shard_files(key: str, inventory: dict[str, str]) -> list[tuple[str, str]]:
    """[(relative path, md5)] of the g and r files of a shard, sorted by path."""
    k = parse_bulk_key(key)
    top = "0" if k["field"] < 1000 else "1"
    out = []
    for q in ([k["quadrant"]] if k["quadrant"] else [1, 2, 3, 4]):
        for flt in ("zg", "zr"):
            rel = f"{top}/field{k['field']:06d}/ztf_{k['field']:06d}_{flt}_c{k['ccd']:02d}_q{q}_dr24.parquet"
            if rel in inventory:
                out.append((rel, inventory[rel]))
    if not out:
        raise ValueError(f"shard {key} has no g or r file in the DR24 inventory")
    return sorted(out)


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _content_length(url: str) -> int | None:
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as r:
            n = r.headers.get("Content-Length")
            return int(n) if n is not None and r.headers.get("Accept-Ranges", "").lower() == "bytes" else None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        return None


def _get_range(url: str, a: int, b: int, slots, retries: int = 6) -> bytes:
    """Bytes a..b (inclusive) of url; one of `slots` (a semaphore) is held while the request runs."""
    for attempt in range(retries + 1):
        with slots:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={a}-{b}"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    if r.status != 206:      # the server ignored the range: do not read the whole file
                        raise RuntimeError(f"HTTP {r.status} instead of 206 for a range request")
                    data = r.read()
                if len(data) == b - a + 1:
                    return data
                err = f"{len(data)} of {b - a + 1} bytes"
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                err = str(e)
        if attempt >= retries:
            raise RuntimeError(f"range {a}-{b} of {url}: {err}")
        time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def _download(url: str, dest: Path, slots) -> None:
    """url to dest. Files larger than PIECE_MB are read as parallel range requests (one connection per piece, at
    most as many at once as `slots` allows, shared by every file of the shard); a single connection to IRSA
    carries only about 0.2-0.4 MB/s. Smaller files, or a server that does not offer ranges, use one GET."""
    piece = PIECE_MB << 20
    n = _content_length(url)
    if n is not None and n > piece:
        with open(dest, "wb") as f:
            f.truncate(n)
        parts = [(a, min(n, a + piece) - 1) for a in range(0, n, piece)]
        lock = threading.Lock()
        with open(dest, "r+b") as f:
            def one(ab):   # each piece is written as soon as it arrives, so at most `slots` pieces are in memory
                data = _get_range(url, ab[0], ab[1], slots)
                with lock:
                    f.seek(ab[0])
                    f.write(data)
            with ThreadPoolExecutor(max_workers=len(parts)) as ex:
                list(ex.map(one, parts))
        return
    with slots:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)


def fetch_file(rel: str, md5: str, cache: Path, offline: bool = False, retries: int = 4, slots=None) -> Path:
    """A bulk file in the cache (downloaded if missing), checked against its MD5. `slots` (a semaphore) caps the
    number of open connections; default one."""
    p = Path(cache) / "lc_dr24" / rel
    if p.exists():
        if _md5(p) == md5:
            return p
        if offline:
            raise RuntimeError(f"cached file {p} does not match its MD5")
    elif offline:
        raise FileNotFoundError(f"no cached bulk file {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    slots = slots if slots is not None else threading.BoundedSemaphore(1)
    for attempt in range(retries + 1):
        try:
            _download(BULK + rel, tmp, slots)
            if _md5(tmp) != md5:
                raise RuntimeError(f"MD5 mismatch for {rel}")
            os.replace(tmp, p)
            return p
        except (urllib.error.URLError, TimeoutError, ConnectionError, RuntimeError) as e:
            if attempt >= retries:
                raise RuntimeError(f"could not fetch {rel}: {e}") from None
            time.sleep(10 * (attempt + 1))
    raise AssertionError("unreachable")


def fetch_shard_files(key: str, cache: Path, offline: bool = False, threads: int = 6) -> list[Path]:
    """The shard's g and r files, MD5-checked. At most `threads` connections to IRSA are open at once, whether
    they carry whole small files or pieces of large ones."""
    files = shard_files(key, load_inventory(cache, offline))
    slots = threading.BoundedSemaphore(max(1, threads))
    with ThreadPoolExecutor(max_workers=len(files)) as ex:
        return list(ex.map(lambda x: fetch_file(x[0], x[1], cache, offline, slots=slots), files))


SCALAR_COLUMNS = ["objectid", "filterid", "objra", "objdec", "nepochs"]
LIST_COLUMNS = ["hmjd", "mag", "magerr", "catflags"]


def read_objects(paths: list[Path], min_epochs: int) -> dict:
    """Scalar columns of the g and r objects with at least min_epochs epochs in the shard's Parquet files, sorted
    by objectid: {objectid, band, ra, dec, nepochs}. Light curves are read later, only for matched objects."""
    import pyarrow.parquet as pq   # needed only for the bulk path
    parts = []
    for path in sorted(paths):
        pf = pq.ParquetFile(path)
        for g in range(pf.num_row_groups):
            t = pf.read_row_group(g, columns=SCALAR_COLUMNS)
            fid = t.column("filterid").to_numpy()
            n = t.column("nepochs").to_numpy()
            keep = np.isin(fid, list(FILTERS)) & (n >= min_epochs)
            parts.append((t.column("objectid").to_numpy().astype(np.int64)[keep],
                          np.array([FILTERS[int(x)] for x in fid[keep]], dtype=np.int64),
                          t.column("objra").to_numpy().astype(float)[keep],
                          t.column("objdec").to_numpy().astype(float)[keep], n[keep].astype(np.int64)))
    cols = [np.concatenate([p[i] for p in parts]) if parts else np.zeros(0) for i in range(5)]
    o = cols[0].astype(np.int64)
    if len(np.unique(o)) != len(o):
        raise RuntimeError("duplicate objectids in one shard")
    order = np.argsort(o, kind="stable")
    return {"objectid": o[order], "band": cols[1].astype(np.int64)[order], "ra": cols[2].astype(float)[order],
            "dec": cols[3].astype(float)[order], "nepochs": cols[4].astype(np.int64)[order]}


def read_light_curves(paths: list[Path], wanted, batch_rows: int = BATCH_ROWS) -> dict[int, tuple]:
    """{objectid: (hmjd, mag, magerr, catflags)} for the wanted objectids (numpy arrays). The files are streamed
    in batches of batch_rows objects and only the wanted rows are kept, so memory stays far below the file's
    decoded size (DR24 files hold one row group of up to several GB)."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    want = pa.array(sorted(int(x) for x in wanted), type=pa.int64())
    out = {}
    if len(want) == 0:
        return out
    for path in sorted(paths):
        pf = pq.ParquetFile(path, pre_buffer=False, buffer_size=1 << 22)
        for b in pf.iter_batches(batch_size=batch_rows, columns=["objectid"] + LIST_COLUMNS, use_threads=False):
            mask = pc.is_in(b.column("objectid"), value_set=want)
            if not pc.any(mask).as_py():
                continue
            t = b.filter(mask)
            oid = t.column("objectid").to_numpy().astype(np.int64)
            arrs = {}
            for c in LIST_COLUMNS:
                col = t.column(c)
                col = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
                col = pa.concat_arrays([col]) if col.offset else col      # offsets relative to its own values
                off = col.offsets.to_numpy()
                vals = col.values
                if vals.null_count:            # a null value is unusable: NaN, or a bad catflags value
                    vals = pc.fill_null(vals, 32768 if c == "catflags" else float("nan"))
                val = vals.to_numpy(zero_copy_only=False)
                arrs[c] = (off, val)
            for i, o in enumerate(oid.tolist()):
                out[o] = tuple(np.asarray(arrs[c][1][arrs[c][0][i]:arrs[c][0][i + 1]],
                                          dtype=np.int64 if c == "catflags" else float) for c in LIST_COLUMNS)
    return out


def _unit(ra, dec):
    ra, dec = np.radians(ra), np.radians(dec)
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], axis=-1)


def _nearest(a_ra, a_dec, b_ra, b_dec):
    """For each a: (index of the nearest b, separation in arcsec). Brute force in blocks (shards are small)."""
    if len(b_ra) == 0:
        return np.full(len(a_ra), -1), np.full(len(a_ra), np.inf)
    ub = _unit(b_ra, b_dec)
    idx, sep = np.empty(len(a_ra), dtype=np.int64), np.empty(len(a_ra))
    ua = _unit(a_ra, a_dec)
    order = np.argsort(b_dec)
    bd = np.asarray(b_dec)[order]
    win = 5.0 / 3600.0
    for i in range(len(a_ra)):
        lo, hi = np.searchsorted(bd, a_dec[i] - win), np.searchsorted(bd, a_dec[i] + win, side="right")
        cand = order[lo:hi]
        if len(cand) == 0:
            idx[i], sep[i] = -1, np.inf
            continue
        dots = ub[cand] @ ua[i]
        j = int(np.argmax(dots))
        idx[i] = int(cand[j])
        sep[i] = math.degrees(math.acos(min(1.0, float(dots[j])))) * 3600.0
    return idx, sep


def pair_gr(objs: dict, radius: float = GR_PAIR_ARCSEC) -> list[dict]:
    """Sources of a shard: g/r object pairs (mutual nearest neighbours within `radius` arcsec) and unpaired objects.
    Each source: {oid_g, oid_r (None if absent), ra, dec (mean of the objects)}; sorted by (oid_g, oid_r)."""
    g = np.nonzero(objs["band"] == 0)[0]
    r = np.nonzero(objs["band"] == 1)[0]
    ra, dec, oid = objs["ra"], objs["dec"], objs["objectid"]
    ig, sg = _nearest(ra[g], dec[g], ra[r], dec[r])
    ir, _ = _nearest(ra[r], dec[r], ra[g], dec[g])
    used_r = set()
    out = []
    for k, gi in enumerate(g):
        j = ig[k]
        if j >= 0 and sg[k] <= radius and ir[j] == k:
            ri = r[j]
            used_r.add(int(j))
            u = _unit(ra[[gi, ri]], dec[[gi, ri]]).sum(0)
            out.append({"oid_g": int(oid[gi]), "oid_r": int(oid[ri]),
                        "ra": math.degrees(math.atan2(u[1], u[0])) % 360.0,
                        "dec": math.degrees(math.asin(u[2] / np.linalg.norm(u)))})
        else:
            out.append({"oid_g": int(oid[gi]), "oid_r": None, "ra": float(ra[gi]), "dec": float(dec[gi])})
    for j, ri in enumerate(r):
        if j not in used_r:
            out.append({"oid_g": None, "oid_r": int(oid[ri]), "ra": float(ra[ri]), "dec": float(dec[ri])})
    return sorted(out, key=lambda s: (s["oid_g"] if s["oid_g"] is not None else -1,
                                      s["oid_r"] if s["oid_r"] is not None else -1))


def match_gaia(sources: list[dict], sample: list[dict], radius: float = MATCH_ARCSEC) -> dict[int, dict]:
    """{gaia source_id: source}: each Gaia star (position moved to ZTF_EPOCH) takes its nearest source within
    `radius`; a source claimed by several stars goes to the nearest (ties: smaller source_id)."""
    if not sources or not sample:
        return {}
    sra = np.array([s["ra"] for s in sources])
    sdec = np.array([s["dec"] for s in sources])
    gra = np.array([float(s["query_ra"]) for s in sample])
    gdec = np.array([float(s["query_dec"]) for s in sample])
    idx, sep = _nearest(gra, gdec, sra, sdec)
    best: dict[int, tuple] = {}
    for k, s in enumerate(sample):
        if idx[k] < 0 or sep[k] > radius:
            continue
        sid = int(s["source_id"])
        cur = best.get(int(idx[k]))
        if cur is None or (sep[k], sid) < (cur[0], cur[1]):
            best[int(idx[k])] = (float(sep[k]), sid)
    return {sid: {**sources[j], "sep_arcsec": d} for j, (d, sid) in best.items()}


def exposure_ids(times_by_band: dict[int, np.ndarray]) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Exposure numbers for the shard: per band, all epoch times sorted, a new exposure where the gap exceeds
    EXPO_GAP_S (the bulk files carry no exposure id; one exposure's hmjd values differ by the heliocentric
    correction across the CCD, under about 15 s). Returns {band: (sorted unique times, exposure id per time)},
    ids unique across bands (band * 10^7 + n)."""
    out = {}
    for b, t in sorted(times_by_band.items()):
        u = np.unique(t)
        if len(u) == 0:
            out[b] = (u, np.zeros(0, dtype=np.int64))
            continue
        new = np.r_[True, np.diff(u) * 86400.0 > EXPO_GAP_S]
        out[b] = (u, b * 10_000_000 + np.cumsum(new).astype(np.int64))
    return out


def sky_circle(ra: np.ndarray, dec: np.ndarray, margin_arcsec: float = 5.0) -> tuple[float, float, float]:
    """A circle (ra, dec, radius in degrees; rounded, radius rounded up) that contains every given position."""
    u = _unit(ra, dec).sum(0)
    u = u / np.linalg.norm(u)
    c_ra = round(math.degrees(math.atan2(u[1], u[0])) % 360.0, 5)
    c_dec = round(math.degrees(math.asin(u[2])), 5)
    cu = _unit(np.array([c_ra]), np.array([c_dec]))[0]
    rmax = math.degrees(math.acos(min(1.0, float(np.min(_unit(ra, dec) @ cu)))))
    return c_ra, c_dec, math.ceil((rmax + margin_arcsec / 3600.0) * 1e4) / 1e4


def bulk_shard_keys(inventory: dict[str, str], sizes_mb: dict[str, float], split_mb: float = SPLIT_MB) -> list[str]:
    """The shard list: one key per field/CCD with g or r data, split into quadrant keys when its g + r volume in
    `sizes_mb` (file name -> MB, from the IRSA directory listing) exceeds split_mb. Sorted."""
    units: dict[tuple, dict] = {}
    for rel in inventory:
        m = _BULK_PATH.match("./" + rel)
        _, field, _, flt, ccd, q = m.groups()
        if flt == "zi":
            continue
        u = units.setdefault((int(field), int(ccd)), {})
        u[int(q)] = u.get(int(q), 0.0) + float(sizes_mb.get(rel.rsplit("/", 1)[1], 0.0))
    keys = []
    for (field, ccd), qs in sorted(units.items()):
        if sum(qs.values()) > split_mb:
            keys += [f"ztf{field:06d}-c{ccd:02d}-q{q}" for q in sorted(qs)]
        else:
            keys.append(f"ztf{field:06d}-c{ccd:02d}")
    return keys


def bulk_shard_sizes(inventory: dict[str, str], sizes_mb: dict[str, float], split_mb: float = SPLIT_MB) -> dict[str, float]:
    """Shard key -> MB a volunteer downloads for it (g + r files), with the same split rule as bulk_shard_keys.
    Goes into the plan (shard_sizes.json) so the SETI Commons desk offers each shard only to a machine with room."""
    units: dict[tuple, dict] = {}
    for rel in inventory:
        _, field, _, flt, ccd, q = _BULK_PATH.match("./" + rel).groups()
        if flt == "zi":
            continue
        u = units.setdefault((int(field), int(ccd)), {})
        u[int(q)] = u.get(int(q), 0.0) + float(sizes_mb.get(rel.rsplit("/", 1)[1], 0.0))
    out: dict[str, float] = {}
    for (field, ccd), qs in sorted(units.items()):
        if sum(qs.values()) > split_mb:
            out.update({f"ztf{field:06d}-c{ccd:02d}-q{q}": round(v, 1) for q, v in sorted(qs.items())})
        else:
            out[f"ztf{field:06d}-c{ccd:02d}"] = round(sum(qs.values()), 1)
    return out


def list_bulk_sizes(inventory: dict[str, str], threads: int = 4) -> dict[str, float]:
    """File name -> size in MB as IRSA's directory listing shows it (one request per field directory, 1286 in all;
    the listing rounds sizes, e.g. '25M'). Used only to build the shard list."""
    dirs = sorted({rel.rsplit("/", 1)[0] for rel in inventory})
    unit = {"K": 1e-3, "M": 1.0, "G": 1e3}

    def one(d):
        html = _http_get(BULK + d + "/", timeout=120).decode("utf-8", "replace")
        out = {}
        for name, size in re.findall(r'href="(ztf_[^"]+\.parquet)".*?\s(\d[\d.]*[KMG]?)\s*$', html, re.M):
            out[name] = float(size.rstrip("KMG")) * unit.get(size[-1], 1e-6)
        return out

    sizes: dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
        for part in ex.map(one, dirs):
            sizes.update(part)
    return sizes


if __name__ == "__main__":   # python ztfdata.py shards  -> the shard keys, one per line (about 1300 small requests)
    import json
    import sys
    if sys.argv[1:] != ["shards"]:
        print("usage: python ztfdata.py shards")
        sys.exit(2)
    inv = load_inventory(Path("cache"))
    sizes = list_bulk_sizes(inv)
    Path("cache").mkdir(exist_ok=True)
    Path("cache/lc_dr24_sizes.json").write_text(json.dumps(sizes, sort_keys=True), encoding="utf-8")
    print("\n".join(bulk_shard_keys(inv, sizes)))
