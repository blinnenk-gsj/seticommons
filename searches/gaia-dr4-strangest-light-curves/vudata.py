"""Data access for the Gaia DR4 latent-space outlier census: bulk VariUnsupervised files and the archive's TAP service.

gaiadr4.vari_unsupervised (101,836,005 rows; checked 2026-12-09) holds, for every variable-candidate light curve, an
18-dimensional latent position (latent_coordinates, with latent_coordinates_error) from one of two variational
models, VADE_FAINT (95,363,528 rows) and VADE_BRIGHT (6,472,477 rows), plus a 2-D visualisation projection.

It is served as 1788 VOParquet bulk files, 15.15 GB in total, at
https://cdn.gea.esac.esa.int/Gaia/gdr4/Variability/VariUnsupervised/data/region=<R>/sector_001/
VariUnsupervised_<R>_001_001.parquet, one file per region. R is a nested HEALPix pixel written as a path (first
character the base pixel 0-9, A=10, B=11, then one digit 0-3 per level; levels 2-6 occur). The folder's
_data_file_sizes.txt and _MD5SUM.txt list every file. Files are 1.0-36.8 MB (median 7.4 MB), so a shard is a run of
consecutive files (see make_shards), downloaded whole and checked against its MD5.

Code adapted (copied, not imported) from the Gaia DR4 grey-dip search's dr4data.py.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from opensetikit import USER_AGENT, sky

CDN = "https://cdn.gea.esac.esa.int/Gaia/gdr4/Variability/VariUnsupervised/"
TAP = "https://gea.esac.esa.int/tap-server/tap"
BASE_CHARS = "0123456789AB"
FILE_RE = re.compile(r"region=([0-9AB][0-3]{1,12})/sector_(\d{3})/VariUnsupervised_\1_\2_(\d{3})\.parquet$")
COLUMNS = ["source_id", "model_name", "latent_coordinates", "latent_coordinates_error"]
MODELS = ("VADE_FAINT", "VADE_BRIGHT")
N_LATENT = 18


# ------------------------------------------------------------------ files and shards

def region_pixel(region: str) -> tuple[int, int]:
    """Nested HEALPix (level, pixel) of a region name such as '0102' (level 3, pixel 18)."""
    pixel = BASE_CHARS.index(region[0])
    for ch in region[1:]:
        pixel = pixel * 4 + int(ch)
    return len(region) - 1, pixel


def file_path(region: str) -> str:
    return f"data/region={region}/sector_001/VariUnsupervised_{region}_001_001.parquet"


def file_url(region: str) -> str:
    return CDN + file_path(region)


def list_files() -> list[dict]:
    """[{region, path, bytes, md5}] for every bulk file, from _data_file_sizes.txt and _MD5SUM.txt."""
    sizes, md5 = {}, {}
    for line in _get(CDN + "_data_file_sizes.txt", timeout=300).decode().splitlines():
        p = line.split()
        if len(p) == 2 and p[0].endswith(".parquet"):
            sizes[p[0].lstrip("./")] = int(p[1])
    for line in _get(CDN + "_MD5SUM.txt", timeout=300).decode().splitlines():
        p = line.split()
        if len(p) == 2 and p[1].endswith(".parquet"):
            md5[p[1].lstrip("*./")] = p[0].lower()
    out = []
    for path, n in sizes.items():
        m = FILE_RE.search(path)
        if not m:
            raise ValueError(f"unexpected bulk file name {path}")
        if m.group(2) != "001" or m.group(3) != "001":
            raise ValueError(f"more than one file per region is not handled: {path}")
        out.append({"region": m.group(1), "path": path, "bytes": n, "md5": md5.get(path)})
    out.sort(key=lambda f: region_sort_key(f["region"]))
    return out


def region_sort_key(region: str) -> tuple[int, int]:
    """Sort regions in source_id (nested HEALPix) order: by the first source_id of the pixel."""
    level, pixel = region_pixel(region)
    return (sky.source_id_range(level, pixel)[0], level)


def make_shards(files: list[dict], target_mb: float, max_mb: float) -> list[dict]:
    """Pack consecutive files (source_id order) into shards of about target_mb. A shard never crosses a HEALPix
    level-0 pixel (12 of them), so a shard stays on one patch of sky. Key: vu-<first region>-<last region>."""
    groups, cur = [], []
    for f in files:
        size = sum(x["bytes"] for x in cur) / 1e6
        new_base = bool(cur) and cur[0]["region"][:1] != f["region"][:1]
        if cur and (new_base or size >= target_mb or size + f["bytes"] / 1e6 > max_mb):
            groups.append(cur)
            cur = []
        cur.append(f)
    groups.append(cur)
    merged: list[list[dict]] = []   # a short group at the end of a base pixel joins the one before it if it fits
    for g in groups:
        mb = sum(x["bytes"] for x in g) / 1e6
        if (merged and mb < target_mb / 2 and merged[-1][0]["region"][:1] == g[0]["region"][:1]
                and mb + sum(x["bytes"] for x in merged[-1]) / 1e6 <= max_mb):
            merged[-1] = merged[-1] + g
        else:
            merged.append(g)
    shards = []
    for g in merged:
        a, b = g[0]["region"], g[-1]["region"]
        shards.append({"key": f"vu-{a}-{b}" if a != b else f"vu-{a}",
                       "spec": {"regions": [f["region"] for f in g], "md5": [f["md5"] for f in g],
                                "bytes": sum(f["bytes"] for f in g)},
                       "size_mb": round(sum(f["bytes"] for f in g) / 1e6, 1)})
    return shards


# ------------------------------------------------------------------ HTTP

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


def download(url: str, size: int, md5: str | None = None, threads: int = 6, piece: int = 4 << 20) -> bytes:
    """A whole file as parallel HTTP range requests, checked against its MD5 when given."""
    pieces = [(s, min(piece, size - s)) for s in range(0, size, piece)]

    def fetch(p):
        s, n = p
        d = _get(url, {"Range": f"bytes={s}-{s + n - 1}"})
        if len(d) != n:
            raise IOError(f"range {s}+{n} of {url} returned {len(d)} bytes")
        return d

    with ThreadPoolExecutor(threads) as ex:
        data = b"".join(ex.map(fetch, pieces))
    if md5 and hashlib.md5(data).hexdigest() != md5:
        raise IOError(f"MD5 mismatch for {url}")
    return data


def read_parquet_bytes(data: bytes):
    """(source_id int64, model code int8 [0=FAINT, 1=BRIGHT], latent float32 (n,18), error float32 (n,18))."""
    import numpy as np
    import pyarrow.parquet as pq

    t = pq.read_table(io.BytesIO(data), columns=COLUMNS, use_threads=False)
    sid = t.column("source_id").to_numpy().astype(np.int64)
    names = t.column("model_name").to_pylist()
    model = np.array([MODELS.index(m) for m in names], dtype=np.int8)
    lat = _fixed_list(t.column("latent_coordinates"))
    err = _fixed_list(t.column("latent_coordinates_error"))
    return sid, model, lat, err


def _fixed_list(col):
    import numpy as np
    import pyarrow as pa

    arr = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
    off = arr.offsets.to_numpy()
    if not (np.diff(off) == N_LATENT).all():
        raise ValueError("a latent vector does not have 18 elements")
    vals = arr.values.to_numpy(zero_copy_only=False).astype(np.float32)
    return vals[off[0]:off[-1]].reshape(-1, N_LATENT)


def read_shard(spec: dict, threads: int = 6):
    """Download every file of a shard. Returns (sid, model, lat, err) concatenated in file order, and info."""
    import numpy as np

    parts, nbytes, t0 = [], 0, time.time()
    for region, md5 in zip(spec["regions"], spec["md5"]):
        url = file_url(region)
        size = int(urllib.request.urlopen(urllib.request.Request(url, method="HEAD",
                                                                 headers={"User-Agent": USER_AGENT}),
                                          timeout=60).headers["Content-Length"])
        data = download(url, size, md5, threads)
        nbytes += len(data)
        parts.append(read_parquet_bytes(data))
    out = tuple(np.concatenate([p[i] for p in parts]) for i in range(4))
    return out, {"bytes": nbytes, "files": len(parts), "download_s": round(time.time() - t0, 1)}


# ------------------------------------------------------------------ TAP (async first, sync fallback)

def tap_query(adql: str, timeout: float = 900) -> list[dict]:
    try:
        return _tap_async(adql, timeout)
    except Exception as e:   # noqa: BLE001 - report and fall back
        print(f"async TAP failed ({str(e)[:200]}); trying sync", flush=True)
        return _tap_sync(adql)


def _tap_sync(adql: str, retries: int = 6) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}).encode()
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(TAP + "/sync", data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=600) as r:
                return list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))
        except urllib.error.HTTPError as e:
            if e.code in (500, 502, 503, 504) and attempt < retries:
                time.sleep(10 * (attempt + 1))
                continue
            raise
    raise AssertionError("unreachable")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _tap_async(adql: str, timeout: float) -> list[dict]:
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "PHASE": "RUN",
                                   "QUERY": adql}).encode()
    loc = None
    for attempt in range(6):
        req = urllib.request.Request(TAP + "/async", data=data, headers={"User-Agent": USER_AGENT})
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


def parse_array(s: str):
    """TAP CSV array '(0.1, -2.3E-4, ...)' -> list of floats."""
    return [float(x) for x in s.strip().strip("()[]").split(",")]


__all__ = ["CDN", "TAP", "MODELS", "N_LATENT", "list_files", "make_shards", "file_url", "download",
           "read_parquet_bytes", "read_shard", "tap_query", "parse_array", "region_pixel"]
