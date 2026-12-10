"""Data access for the Gaia DR4 short-timescale beacon search: bulk per-CCD photometry files and the archive's TAP.

Adapted (copied, not imported) from searches/gaia-dr4-grey-dips/dr4data.py.

Gaia DR4 per-CCD G photometry (epoch_photometry_ccd, 23-29 TB) is not a TAP table. Its bright part, G < 16, is
the "Golden sample" bulk product (checked 2026-12-09):

* https://cdn.gea.esac.esa.int/Gaia/gdr4/Golden_sample/EpochPhotometryCcdGoldenSample/data/ holds 5225 VOParquet
  files, 1.303 TB in total (mean 249 MB, median 298 MB), listed in _data_file_sizes.txt. One row per field-of-view
  transit: sm_flux and the nine AF fluxes (af_flux, a list AF1..AF9), per-CCD flag arrays and the transit flags.
  Files sit in region=<R>/sector_001/ folders, R being a nested HEALPix pixel written as a path (base pixel 0-9, A,
  B, then one digit 0-3 per level; levels 2-6 occur). Inside a region the files are numbered in source_id order.
* gaiadr4.vari_short_timescale (8,386,659 rows) and gaiadr4.gaia_source are TAP tables. vari_short_timescale is
  also bulk (Variability/VariShortTimescale, one file per region, the same 1788 regions as the Golden sample).

The pipeline reads only the columns it needs from one Golden-sample file with parallel HTTP range requests and
runs one asynchronous TAP job for the short-timescale rows of the file's source_id interval.
"""
from __future__ import annotations

import csv
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from opensetikit import USER_AGENT, sky, tap

CDN = "https://cdn.gea.esac.esa.int/Gaia/gdr4/Golden_sample/EpochPhotometryCcdGoldenSample/"
TAP = "https://gea.esac.esa.int/tap-server/tap"
KEY_RE = re.compile(r"^cc-([0-9AB][0-3]{0,12})-(\d{3})-(\d{3})$")
BASE_CHARS = "0123456789AB"

# Columns read from the bulk files. Skipped: af_obs_time (the largest column; the CCD times are sm_obs_time plus
# fixed offsets, see search.AF_OFFSET_S), af_flux_error / af_flux_over_error / af_mag (the noise model is
# empirical), sm_flux_error, sm_flux_over_error, sm_mag, ccd_proc_geom.
CCD_COLUMNS = ["source_id", "transit_id", "sm_obs_time", "sm_flux", "af_flux", "transit_acq_flags",
               "ccd_acq_flags", "transit_proc_flags", "ccd_proc_flags", "phot_ccd_proc_flags"]


# ------------------------------------------------------------------ shard keys <-> bulk files

def shard_key(path: str) -> str:
    """'./data/region=0102/sector_001/EpochPhotometryCcdGoldenSample_0102_001_003.parquet' -> 'cc-0102-001-003'."""
    m = re.search(r"EpochPhotometryCcdGoldenSample_([0-9AB]+)_(\d{3})_(\d{3})\.parquet$", path)
    if not m:
        raise ValueError(f"not a Golden-sample per-CCD photometry file name: {path}")
    return f"cc-{m.group(1)}-{m.group(2)}-{m.group(3)}"


def file_url(region: str, sector: str, num: str) -> str:
    return (f"{CDN}data/region={region}/sector_{sector}/"
            f"EpochPhotometryCcdGoldenSample_{region}_{sector}_{num}.parquet")


def parse_key(key: str) -> dict:
    """The bulk file, HEALPix pixel and source_id range of the region of a shard key."""
    m = KEY_RE.match(key)
    if not m:
        raise ValueError(f"shard key {key!r} is not of the form cc-<region>-<sector>-<file>")
    region, sector, num = m.groups()
    level, pixel = region_pixel(region)
    lo, hi = sky.source_id_range(level, pixel)
    return {"key": key, "region": region, "sector": sector, "file": num, "healpix_level": level,
            "healpix_pixel": pixel, "region_source_id_min": lo, "region_source_id_max": hi,
            "url": file_url(region, sector, num)}


def region_pixel(region: str) -> tuple[int, int]:
    """Nested HEALPix (level, pixel) of a bulk-file region name such as '0102' (level 3, pixel 18)."""
    pixel = BASE_CHARS.index(region[0])
    for ch in region[1:]:
        pixel = pixel * 4 + int(ch)
    return len(region) - 1, pixel


# ------------------------------------------------------------------ HTTP range reads

def _get(url: str, headers: dict | None = None, timeout: float = 120, retries: int = 6) -> bytes:
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")


class RangeFile(io.RawIOBase):
    """A read-only, seekable view of a remote file. Byte ranges can be prefetched in parallel; anything not
    prefetched is fetched on demand. Counts the bytes it downloads."""

    def __init__(self, url: str, size: int | None = None, threads: int = 6, piece: int = 8 << 20):
        super().__init__()
        self.url, self.threads, self.piece = url, threads, piece
        self.pos, self.nbytes, self.ncalls = 0, 0, 0
        self.chunks: dict[int, bytes] = {}
        if size is None:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
            for attempt in range(6):
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        size = int(r.headers["Content-Length"])
                    break
                except urllib.error.HTTPError as e:
                    if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                        time.sleep(5 * (attempt + 1))
                        continue
                    raise
        self.size = size

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else (self.pos + off if whence == 1 else self.size + off)
        return self.pos

    def _fetch(self, start: int, length: int) -> bytes:
        d = _get(self.url, {"Range": f"bytes={start}-{start + length - 1}"})
        if len(d) != length:
            raise IOError(f"range {start}+{length} of {self.url} returned {len(d)} bytes")
        self.nbytes += len(d)
        self.ncalls += 1
        return d

    def prefetch(self, ranges: list[tuple[int, int]], merge_gap: int = 1 << 16) -> None:
        """Download (start, length) ranges in parallel, merged when close and split into pieces."""
        rs = sorted((s, s + n) for s, n in ranges if n > 0)
        merged: list[list[int]] = []
        for s, e in rs:
            if merged and s <= merged[-1][1] + merge_gap:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        pieces = [(s, min(self.piece, e - s)) for a, e in merged for s in range(a, e, self.piece)]
        with ThreadPoolExecutor(self.threads) as ex:
            for (s, _n), d in zip(pieces, ex.map(lambda p: self._fetch(*p), pieces)):
                self.chunks[s] = d

    def _read_at(self, pos: int, n: int) -> bytes:
        out, p, end = [], pos, min(self.size, pos + n)
        starts = sorted(self.chunks)
        while p < end:
            hit = None
            for s in starts:   # few dozen chunks per file: a linear scan is fine
                if s <= p < s + len(self.chunks[s]):
                    hit = s
                    break
            if hit is None:
                nxt = min([s for s in starts if s > p] + [end])
                d = self._fetch(p, nxt - p)
                self.chunks[p] = d
                starts = sorted(self.chunks)
                continue
            c = self.chunks[hit]
            take = c[p - hit: min(len(c), end - hit)]
            out.append(take)
            p += len(take)
        return b"".join(out)

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        if n == 0 or self.pos >= self.size:
            return b""
        d = self._read_at(self.pos, n)
        self.pos += len(d)
        return d

    def readinto(self, b):
        d = self.read(len(b))
        b[:len(d)] = d
        return len(d)


def _open_footer(url: str, threads: int = 6, tail: int = 1 << 18):
    import pyarrow.parquet as pq
    f = RangeFile(url, threads=threads)
    n = min(f.size, tail)
    f.chunks[f.size - n] = f._fetch(f.size - n, n)   # footer (metadata), usually in one request
    return f, pq.ParquetFile(f, pre_buffer=False)


def _sid_range(md) -> tuple[int | None, int | None]:
    names = [md.row_group(0).column(j).path_in_schema for j in range(md.num_columns)]
    k = names.index("source_id")
    smin = smax = None
    for i in range(md.num_row_groups):
        st = md.row_group(i).column(k).statistics
        if st is not None and st.has_min_max:
            smin = st.min if smin is None else min(smin, st.min)
            smax = st.max if smax is None else max(smax, st.max)
    return smin, smax


def file_source_id_range(url: str) -> tuple[int, int, int]:
    """(min source_id, max source_id, bytes downloaded) from a bulk file's footer statistics only."""
    f, pf = _open_footer(url)
    lo, hi = _sid_range(pf.metadata)
    return lo, hi, f.nbytes


def read_ccd_photometry(url: str, columns=CCD_COLUMNS, threads: int = 6):
    """Read the given columns of one Golden-sample per-CCD file. Returns (dict of numpy arrays, info). List
    columns come back as 2-D arrays (rows x list length, padded with NaN or -1). info has the file's row count,
    its source_id range from the footer statistics, and the bytes downloaded."""
    f, pf = _open_footer(url, threads)
    md = pf.metadata
    names = [md.row_group(0).column(j).path_in_schema for j in range(md.num_columns)]
    roots = [n.split(".")[0] for n in names]
    want = [j for j, r in enumerate(roots) if r in columns]
    ranges = []
    for i in range(md.num_row_groups):
        rg = md.row_group(i)
        for j in want:
            c = rg.column(j)
            start = c.dictionary_page_offset if c.has_dictionary_page and c.dictionary_page_offset else c.data_page_offset
            ranges.append((start, c.total_compressed_size))
    f.prefetch(ranges)
    tb = pf.read(columns=list(columns), use_threads=False)
    out = {}
    for c in columns:
        col = tb.column(c).combine_chunks()
        if hasattr(col.type, "value_type"):
            out[c] = list_to_2d(col)
        else:
            out[c] = col.to_numpy(zero_copy_only=False)
    smin, smax = _sid_range(md)
    info = {"file_rows": md.num_rows, "source_id_min": smin, "source_id_max": smax, "bytes": f.nbytes,
            "requests": f.ncalls, "file_bytes": f.size}
    return out, info


def list_to_2d(col):
    """A pyarrow list array -> 2-D numpy array (float columns as float64 padded with NaN, integer columns as int32
    padded with -1)."""
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    lens = pc.list_value_length(col).fill_null(0).to_numpy(zero_copy_only=False).astype(np.int64)
    width = int(lens.max()) if len(lens) else 0
    vals = pc.list_flatten(col)
    is_float = pa.types.is_floating(vals.type)
    v = vals.to_numpy(zero_copy_only=False).astype(float if is_float else np.int32)
    out = np.full((len(lens), width), np.nan if is_float else -1, dtype=float if is_float else np.int32)
    rows = np.repeat(np.arange(len(lens)), lens)
    starts = np.r_[0, np.cumsum(lens)[:-1]]
    cols = np.arange(len(v)) - np.repeat(starts, lens)
    out[rows, cols] = v
    return out


# ------------------------------------------------------------------ TAP (async first: the sync queue overflows)

def tap_query(adql: str, timeout: float = 900) -> list[dict]:
    """Run ADQL as an asynchronous TAP job (polite polling, retries on 5xx); fall back to the kit's sync client."""
    try:
        return _tap_async(adql, timeout)
    except Exception as e:   # noqa: BLE001 - report and fall back
        print(f"async TAP failed ({e}); trying sync", flush=True)
        return tap.tap_sync(adql, TAP, timeout=300, retries=6)


def _tap_async(adql: str, timeout: float) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    loc = None
    for attempt in range(6):
        req = urllib.request.Request(TAP + "/async", data=data, headers={"User-Agent": USER_AGENT})
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=120) as r:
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
        phase = _get(loc + "/phase", timeout=60).decode().strip()
        if phase == "COMPLETED":
            break
        if phase in ("ERROR", "ABORTED"):
            xml = _get(loc, timeout=60).decode("utf-8", "replace")
            msg = re.findall(r"<uws:message><!\[CDATA\[(.*?)\]\]>", xml, re.S)
            raise RuntimeError(f"TAP job {phase}: {(msg[0] if msg else xml)[:400]}")
        if time.time() - t0 > timeout:
            raise TimeoutError(f"TAP job still {phase} after {timeout} s: {loc}")
        time.sleep(wait)
        wait = min(wait * 1.5, 20)
    text = _get(loc + "/results/result", timeout=600).decode("utf-8")
    return list(csv.DictReader(io.StringIO(text)))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def list_bulk_files() -> list[tuple[str, int]]:
    """(path, bytes) of every Golden-sample per-CCD file, from the CDN's _data_file_sizes.txt."""
    text = _get(CDN + "_data_file_sizes.txt", timeout=300).decode()
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].endswith(".parquet"):
            out.append((parts[0].lstrip("./"), int(parts[1])))
    return out


__all__ = ["CDN", "TAP", "CCD_COLUMNS", "shard_key", "parse_key", "file_url", "region_pixel", "RangeFile",
           "file_source_id_range", "read_ccd_photometry", "list_to_2d", "tap_query", "list_bulk_files"]
