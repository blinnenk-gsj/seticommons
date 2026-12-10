"""Data access for the Breakthrough Listen bycatch search: the BL open-data API, file headers read with one HTTP
range request, and Gaia DR4 cone searches through the ESA archive's TAP service.

Everything here is read-only and public:

* BL API (http://seti.berkeley.edu/opendata/api/): ``list-targets`` gives every target name; ``query-files?target=``
  gives one JSON record per file (ra, decl, mjd, center_freq, telescope, file_type, size, md5sum, url).
  One request at a time, at least ``API_PAUSE`` seconds apart.
* File headers: the first 64 kB of an HDF5 file (read with h5py through a range-request file object) or of a SIGPROC
  filterbank file hold the header: fch1, foff, nchans, tsamp, tstart, src_raj, src_dej and the data shape, which give
  the frequency coverage, the channel width and the integration time actually in the file. Only the header bytes are
  downloaded, never the spectra.
* Gaia DR4 (https://gea.esac.esa.int/tap-server/tap): one cone query per distinct pointing position.

User-Agent "SETICommons-kit" on every request; nothing else about the caller is sent.
"""
from __future__ import annotations

import csv
import io
import json
import re
import struct
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "SETICommons-kit"
API = "http://seti.berkeley.edu/opendata/api/"
TAP = "https://gea.esac.esa.int/tap-server/tap"
API_PAUSE = 1.0          # seconds between BL API requests (politeness)
HEADER_PAUSE = 0.5       # seconds between header range requests to bldata.berkeley.edu
TAP_PAUSE = 0.5          # seconds between Gaia TAP queries
TAP_ROUNDS = 4           # sync then async, up to 4 rounds with growing pauses (the archive is sometimes busy)
HEADER_BYTES = 1 << 16   # first range request; enough for filterbank headers and most HDF5 headers
MAX_HEADER_BLOCKS = 16   # an HDF5 header whose metadata lies further in is read block by block, at most 1 MB

_last = {"api": 0.0, "hdr": 0.0, "tap": 0.0}
STATS = {"api_requests": 0, "api_bytes": 0, "header_requests": 0, "header_bytes": 0, "tap_queries": 0,
         "tap_bytes": 0}


def _wait(kind: str, pause: float) -> None:
    dt = time.time() - _last[kind]
    if dt < pause:
        time.sleep(pause - dt)
    _last[kind] = time.time()


def _open(req: urllib.request.Request, timeout: float, retries: int = 5) -> bytes:
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt < retries:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise
    raise AssertionError("unreachable")


# ------------------------------------------------------------------ BL API

def list_targets() -> list[str]:
    _wait("api", API_PAUSE)
    b = _open(urllib.request.Request(API + "list-targets", headers={"User-Agent": USER_AGENT}), 300)
    STATS["api_requests"] += 1
    STATS["api_bytes"] += len(b)
    return json.loads(b)


def query_files(target: str, timeout: float = 600) -> tuple[int, list[dict]]:
    """(HTTP status, file records) for one target name. A failed name returns its status and no records; the
    pipeline lists it in the output instead of stopping."""
    url = API + "query-files?" + urllib.parse.urlencode({"target": target})
    _wait("api", API_PAUSE)
    try:
        b = _open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout)
    except urllib.error.HTTPError as e:
        return e.code, []
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        return 0, []
    STATS["api_requests"] += 1
    STATS["api_bytes"] += len(b)
    d = json.loads(b)
    return 200, list(d.get("data") or [])


# ------------------------------------------------------------------ file headers

class _RangeFile(io.RawIOBase):
    """Read-only file object over a remote file that fetches 64 kB blocks by HTTP range request when they are
    first read. The first block comes with the object; at most MAX_HEADER_BLOCKS blocks are ever fetched, so reading
    a header can never turn into downloading the spectra."""

    def __init__(self, url: str, first: bytes, size: int):
        self.url, self.size, self.pos = url, size, 0
        self.blocks = {0: first}

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def _block(self, i: int) -> bytes:
        if i not in self.blocks:
            if len(self.blocks) >= MAX_HEADER_BLOCKS:
                raise OSError(f"header needs more than {MAX_HEADER_BLOCKS} blocks of {HEADER_BYTES} bytes")
            self.blocks[i] = fetch_range(self.url, i * HEADER_BYTES, min(self.size, (i + 1) * HEADER_BYTES) - 1)
        return self.blocks[i]

    def readinto(self, b):
        n = min(len(b), max(0, self.size - self.pos))
        out = bytearray()
        while len(out) < n:
            i, o = divmod(self.pos + len(out), HEADER_BYTES)
            out += self._block(i)[o:o + n - len(out)]
        b[:n] = out
        self.pos += n
        return n


def fetch_range(url: str, start: int, end: int) -> bytes:
    """Bytes start..end (inclusive) of a remote file."""
    _wait("hdr", HEADER_PAUSE)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
    data = _open(req, 120)
    STATS["header_requests"] += 1
    STATS["header_bytes"] += len(data)
    return data


def fetch_head(url: str) -> tuple[bytes, int]:
    """First HEADER_BYTES of a file and its total size (from Content-Range)."""
    _wait("hdr", HEADER_PAUSE)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes=0-{HEADER_BYTES - 1}"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
                cr = r.headers.get("Content-Range") or ""
                size = int(cr.rsplit("/", 1)[1]) if "/" in cr else int(r.headers.get("Content-Length") or len(data))
            STATS["header_requests"] += 1
            STATS["header_bytes"] += len(data)
            return data, size
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt < 5:
                time.sleep(min(120, 5 * 2 ** attempt))
                continue
            raise
    raise AssertionError("unreachable")


def _sigproc(data: bytes, size: int) -> dict:
    """Parse a SIGPROC filterbank header (HEADER_START ... HEADER_END)."""
    def rd_str(p):
        n = struct.unpack("<i", data[p:p + 4])[0]
        return data[p + 4:p + 4 + n].decode("ascii", "replace"), p + 4 + n
    s, p = rd_str(0)
    if s != "HEADER_START":
        raise ValueError("not a filterbank header")
    ints = {"telescope_id", "machine_id", "data_type", "nchans", "nbits", "nifs", "nbeams", "ibeam", "barycentric",
            "pulsarcentric"}
    dbl = {"fch1", "foff", "tstart", "tsamp", "src_raj", "src_dej", "az_start", "za_start", "refdm", "period"}
    h = {}
    while True:
        key, p = rd_str(p)
        if key == "HEADER_END":
            break
        if key in ints:
            h[key] = struct.unpack("<i", data[p:p + 4])[0]
            p += 4
        elif key in dbl:
            h[key] = struct.unpack("<d", data[p:p + 8])[0]
            p += 8
        elif key in ("source_name", "rawdatafile"):
            h[key], p = rd_str(p)
        else:
            raise ValueError(f"unknown filterbank header key {key!r}")
    bps = h["nchans"] * h.get("nifs", 1) * h["nbits"] // 8
    h["ntime"] = (size - p) // bps if bps else 0
    return h


def _sigproc_angle(v: float) -> float:
    """SIGPROC packs angles as ddmmss.s (or hhmmss.s); returns the value in hours or degrees."""
    sign = -1.0 if v < 0 else 1.0
    v = abs(v)
    d = int(v // 10000)
    m = int((v - d * 10000) // 100)
    s = v - d * 10000 - m * 100
    return sign * (d + m / 60.0 + s / 3600.0)


def read_header(url: str) -> dict:
    """Header of one BL file from its first 64 kB. Returns fch1 and foff (MHz), nchans, ntime, tsamp (s), tstart
    (MJD), src_ra and src_dec (deg, as written in the header), and the format."""
    data, size = fetch_head(url)
    out = {"url": url, "bytes_read": len(data), "size": size}
    if data[:8] == b"\x89HDF\r\n\x1a\n":
        import h5py   # only needed for HDF5 headers
        rf = _RangeFile(url, data, size)
        with h5py.File(rf, "r") as f:
            d = f["data"]
            a = {k: (v.decode() if isinstance(v, bytes) else v) for k, v in d.attrs.items()}
            shape = d.shape
        out.update(fmt="hdf5", ntime=int(shape[0]), nifs=int(shape[1]), nchans=int(a["nchans"]),
                   bytes_read=sum(len(x) for x in rf.blocks.values()))
    else:
        a = _sigproc(data, size)
        out.update(fmt="filterbank", ntime=int(a["ntime"]), nifs=int(a.get("nifs", 1)), nchans=int(a["nchans"]))
    raj, dej = a.get("src_raj"), a.get("src_dej")
    if out["fmt"] == "filterbank" and raj is not None:      # SIGPROC: hhmmss.s and ddmmss.s
        raj, dej = _sigproc_angle(raj), _sigproc_angle(dej)
    out.update(fch1=float(a["fch1"]), foff=float(a["foff"]), tsamp=float(a["tsamp"]), tstart=float(a["tstart"]),
               src_ra=None if raj is None else float(raj) * 15.0, src_dec=None if dej is None else float(dej),
               telescope_id=int(a.get("telescope_id", -1)), source_name=str(a.get("source_name", "")))
    return out


# ------------------------------------------------------------------ Gaia DR4

def tap_query(adql: str, timeout: float = 1800, rounds: int | None = None) -> list[dict]:
    """Run ADQL: synchronous first (fast for small cones); if the sync job times out or fails, as an asynchronous
    job with polite polling. CSV result as dicts of strings."""
    err = None
    rounds = rounds or TAP_ROUNDS
    for attempt in range(rounds):
        if attempt:
            time.sleep(60 * attempt)       # a busy archive: wait, then try again
        try:
            return tap_sync(adql)
        except RuntimeError as e:
            print(f"    sync TAP failed ({str(e)[:120]}); trying an async job", flush=True)
        try:
            return tap_async(adql, timeout)
        except (RuntimeError, TimeoutError) as e:
            err = e
            print(f"    async TAP failed ({str(e)[:120]})", flush=True)
    raise RuntimeError(f"TAP query failed {rounds} times: {err}")


def tap_sync(adql: str, timeout: float = 300, retries: int = 4) -> list[dict]:
    """Synchronous TAP query. Busy-server answers are retried with a growing pause; a job timeout (HTTP 408) or
    an error document raises RuntimeError so that the caller can switch to an async job."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}).encode()
    req = urllib.request.Request(TAP + "/sync", data=data, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        _wait("tap", TAP_PAUSE)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
            STATS["tap_queries"] += 1
            STATS["tap_bytes"] += len(b)
            text = b.decode("utf-8")
            if text.lstrip().startswith("<"):
                raise RuntimeError("TAP returned an error document: " + " ".join(re.sub(r"<[^>]+>", " ", text).split())[:300])
            return list(csv.DictReader(io.StringIO(text)))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(120, 10 * (attempt + 1)))
                continue
            msg = re.sub(r"<[^>]+>", " ", e.read()[:3000].decode("utf-8", "replace"))
            raise RuntimeError(f"TAP query failed with HTTP {e.code}: {' '.join(msg.split())[:300]}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < retries:
                time.sleep(min(120, 10 * (attempt + 1)))
                continue
            raise RuntimeError(f"TAP query failed: {e}") from None
    raise AssertionError("unreachable")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _get(url: str, timeout: float = 120) -> bytes:
    return _open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout)


def tap_async(adql: str, timeout: float = 1800) -> list[dict]:
    """Asynchronous TAP job: create (PHASE=RUN), poll the phase with a growing pause, fetch the CSV result."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    loc = None
    for attempt in range(6):
        _wait("tap", TAP_PAUSE)
        req = urllib.request.Request(TAP + "/async", data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=120) as r:
                loc = r.headers.get("Location") or r.geturl()
            break
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303):
                loc = e.headers.get("Location")
                break
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    if not loc:
        raise RuntimeError("TAP async job was not created")
    t0, wait = time.time(), 2.0
    while True:
        phase = _get(loc + "/phase", 60).decode().strip()
        if phase == "COMPLETED":
            break
        if phase in ("ERROR", "ABORTED"):
            xml = _get(loc, 60).decode("utf-8", "replace")
            msg = re.findall(r"<uws:message><!\[CDATA\[(.*?)\]\]>", xml, re.S)
            raise RuntimeError(f"TAP job {phase}: {(msg[0] if msg else xml)[:300]}")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"TAP job still {phase} after {timeout} s")
        time.sleep(wait)
        wait = min(wait * 1.5, 20)
    b = _get(loc + "/results/result", 900)
    STATS["tap_queries"] += 1
    STATS["tap_bytes"] += len(b)
    return list(csv.DictReader(io.StringIO(b.decode("utf-8"))))


__all__ = ["USER_AGENT", "API", "TAP", "STATS", "list_targets", "query_files", "read_header", "fetch_head",
           "tap_sync", "tap_async", "tap_query"]
