"""Breakthrough Listen open-data access for the high-drift narrowband search.

* `query_files(target)`: the BL open-data API (plain HTTP; HTTPS on seti.berkeley.edu had an expired certificate
  on 2026-12-06/07). The `target` parameter is a prefix match (`GJ699` also returns `GJ699_OFF`).
* `cadences_from_rows(rows)`: groups GBT `gpuspec.0002.h5` files into ON-OFF cadences (ABACAD or ABABAB) per
  session and band.
* `RangeFile`: a read-only, seekable file object over HTTP range requests (or over a local "range pack" saved
  with --save-input). h5py opens it directly, so only the HDF5 metadata and the compressed chunks of the wanted
  frequency columns are downloaded.
* `read_subband(source, c0, c1)`: the (n_spectra, c1 - c0) float32 power array of one 0002 file.

0002 files (Lebofsky et al. 2019, arXiv:1906.07391): dataset `data`, shape (n_spectra, 1, n_chans), float32,
chunks (5, 1, 4096) bitshuffle-LZ4 compressed (HDF5 filter 32008; `hdf5plugin` registers it), stored in time-major
order, so one frequency column range of one time-chunk row is one contiguous byte range. 1024 fine channels of
2.861 kHz per 2.9297 MHz coarse channel; about 1.06 s per spectrum, about 277 spectra per 5-minute scan.
"""
from __future__ import annotations

import bisect
import hashlib
import io
import json
import re
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

UA = "SETICommons-kit"
API = "http://seti.berkeley.edu/opendata/api"
CHUNK_CHANS = 4096          # frequency length of one HDF5 chunk in the 0002 files
NFINE = 1024                # fine channels per coarse channel in the 0002 product
BLOCK = 1 << 16             # metadata read granularity (bytes)
PACK_MAGIC = b"SCRANGE1"

# band of a GBT receiver from the file's centre frequency (MHz)
BANDS = (("L", 1000.0, 2000.0), ("S", 2000.0, 3500.0), ("C", 3500.0, 8500.0), ("X", 8500.0, 12500.0))
NAME_RE = re.compile(r"guppi_(\d{5})_(\d{5})_(.+)_(\d{4})\.gpuspec\.0002\.h5$")


def band_of(center_mhz: float) -> str | None:
    for b, lo, hi in BANDS:
        if lo <= center_mhz < hi:
            return b
    return None


# ------------------------------------------------------------------ HTTP

def _get(url: str, headers: dict | None = None, timeout: float = 300.0, tries: int = 5) -> tuple[bytes, dict]:
    h = {"User-Agent": UA, **(headers or {})}
    err = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            err = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            err = e
        time.sleep(2.0 * (k + 1))
    raise RuntimeError(f"GET {url} failed after {tries} tries: {err}")


def query_files(target: str, timeout: float = 600.0) -> list[dict]:
    """All archive files whose target name starts with `target` (the API matches a prefix)."""
    url = f"{API}/query-files?target={urllib.parse.quote(target)}"
    body, _ = _get(url, timeout=timeout)
    d = json.loads(body)
    if isinstance(d, dict) and d.get("result") == "error":
        raise RuntimeError(f"API error for {target!r}: {d.get('message')}")
    return d.get("data", []) if isinstance(d, dict) else []


# ------------------------------------------------------------------ cadences

def parse_row(r: dict) -> dict | None:
    """A GBT 0002 HDF5 file row, with session, scan number and band; None for anything else."""
    url = r.get("url") or ""
    m = NAME_RE.search(url)
    if not m or r.get("telescope") != "GBT" or r.get("file_type") != "HDF5":
        return None
    band = band_of(float(r["center_freq"]))
    if band is None:
        return None
    parts = urllib.parse.urlparse(url).path.split("/")
    session = parts[2] if len(parts) > 3 else "?"          # e.g. AGBT16A_999_81
    return {"url": url, "md5": r.get("md5sum"), "size": int(r.get("size") or 0), "target": r.get("target"),
            "mjd": float(r["mjd"]), "ra": r.get("ra"), "dec": r.get("decl"), "band": band,
            "center_freq": float(r["center_freq"]), "session": session, "imjd": int(m.group(1)),
            "sec": int(m.group(2)), "scan": int(m.group(4)), "node": url.split("/")[-1].split("_guppi")[0]}






def cadences_from_rows(rows: list[dict], max_gap_min: float = 12.0) -> list[dict]:
    """ON-OFF cadences: six consecutive 0002 scans of one session, band and node set, at most max_gap_min apart,
    with scans 1, 3, 5 on one target T and scans 2, 4, 6 on other targets (T_OFF or other stars). Each file is
    used once (the earliest cadence that contains it)."""
    files = {}
    for r in rows:
        p = parse_row(r)
        if p:
            files[p["url"]] = p
    groups: dict[tuple, list[dict]] = {}
    for p in files.values():
        groups.setdefault((p["session"], p["band"], p["node"], p["center_freq"]), []).append(p)
    out = []
    for key, g in sorted(groups.items()):
        g.sort(key=lambda p: (p["mjd"], p["url"]))
        used = set()
        for i in range(len(g) - 5):
            s = g[i:i + 6]
            if any(p["url"] in used for p in s):
                continue
            gaps = [(b["mjd"] - a["mjd"]) * 1440.0 for a, b in zip(s, s[1:])]
            if not all(0 < x <= max_gap_min for x in gaps):
                continue
            on = s[0]["target"]
            if not (s[2]["target"] == on and s[4]["target"] == on):
                continue
            if any(s[j]["target"] == on for j in (1, 3, 5)):   # OFF scans: T_OFF or other stars
                continue
            cid = f"c{s[0]['imjd']}_{s[0]['sec']:05d}"
            out.append({"cadence": cid, "target": on, "band": s[0]["band"], "session": s[0]["session"],
                        "center_freq": s[0]["center_freq"], "mjd": s[0]["mjd"], "ra": s[0]["ra"], "dec": s[0]["dec"],
                        "files": [{k: p[k] for k in ("url", "md5", "size", "target", "mjd", "scan")} for p in s]})
            used.update(p["url"] for p in s)
    return out


def safe_name(name: str, n: int = 20) -> str:
    return re.sub(r"[^A-Za-z0-9.+-]", "-", name or "x")[:n]


def shard_key(cadence: dict, part: int) -> str:
    """Shard key: cadence id (first ON file's guppi_<imjd>_<sec>), target and 187.5-MHz part, max 40 chars."""
    return f"{cadence['cadence']}.{safe_name(cadence['target'])}.p{part}"


def parse_key(key: str) -> tuple[str, int]:
    m = re.match(r"^(c\d{5}_\d{5})\..*\.p(\d+)$", key)
    if not m:
        raise KeyError(f"not a shard key of this search: {key!r}")
    return m.group(1), int(m.group(2))


# ------------------------------------------------------------------ range-read file object

class RangeFile(io.RawIOBase):
    """Read-only file over HTTP range requests, with a byte-range cache. Or, with pack=..., over a local range pack
    (the ranges saved by an earlier live run): then nothing is downloaded and a read outside the saved ranges fails."""

    def __init__(self, url: str | None = None, size: int | None = None, pack: str | Path | None = None):
        super().__init__()
        self.url, self.pos, self.bytes_fetched, self.requests = url, 0, 0, 0
        self.trace: list[int] | None = None
        self.starts: list[int] = []
        self.chunks: list[bytes] = []
        self.offline = pack is not None
        if pack is not None:
            meta = self._load_pack(Path(pack))
            self.url, self.size = meta["url"], int(meta["size"])
        else:
            self.size = int(size) if size else self._head_size()

    # cache -------------------------------------------------------
    def _insert(self, start: int, data: bytes) -> None:
        if not data:
            return
        i = bisect.bisect_left(self.starts, start)
        self.starts.insert(i, start)
        self.chunks.insert(i, data)

    def _lookup(self, start: int, n: int) -> bytes | None:
        i = bisect.bisect_right(self.starts, start) - 1
        for j in range(i, max(-1, i - 16), -1):
            s, d = self.starts[j], self.chunks[j]
            if start + n <= s + len(d):
                return d[start - s:start - s + n]
        return None

    # network -----------------------------------------------------
    def _head_size(self) -> int:
        _, h = _get(self.url, {"Range": "bytes=0-0"})
        cr = {k.lower(): v for k, v in h.items()}.get("content-range", "")
        m = re.search(r"/(\d+)$", cr)
        if not m:
            raise RuntimeError(f"server gave no Content-Range for {self.url}")
        return int(m.group(1))

    def fetch(self, start: int, end: int) -> bytes:
        """Bytes [start, end) from the server (one range request); cached."""
        if self.offline:
            raise RuntimeError(f"offline input is missing bytes {start}-{end} of {self.url}")
        body, _ = _get(self.url, {"Range": f"bytes={start}-{end - 1}"})
        if len(body) != end - start:
            raise RuntimeError(f"short range read {start}-{end} of {self.url}: {len(body)} bytes")
        self.bytes_fetched += len(body)
        self.requests += 1
        return body

    def prefetch(self, ranges: list[tuple[int, int]], threads: int = 6) -> None:
        todo = [(a, b) for a, b in ranges if self._lookup(a, b - a) is None]
        if not todo:
            return
        with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
            for (a, _), data in zip(todo, ex.map(lambda r: self.fetch(*r), todo)):
                self._insert(a, data)

    # io.RawIOBase ------------------------------------------------
    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def readinto(self, b):
        n = min(len(b), max(0, self.size - self.pos))
        if n == 0:
            return 0
        if self.trace is not None:
            self.trace.append(self.pos)
        data = self._lookup(self.pos, n)
        if data is None:
            a = (self.pos // BLOCK) * BLOCK
            e = min(self.size, -(-(self.pos + n) // BLOCK) * BLOCK)
            self._insert(a, self.fetch(a, e))
            data = self._lookup(self.pos, n)
        b[:n] = data
        self.pos += n
        return n

    # range packs -------------------------------------------------
    def save_pack(self, path: str | Path) -> None:
        """Write every cached byte range to one file: magic, header length, JSON header, then the bytes."""
        ranges, blobs, off = [], [], 0
        for s, d in zip(self.starts, self.chunks):
            ranges.append([s, len(d)])
            blobs.append(d)
        head = json.dumps({"url": self.url, "size": self.size, "ranges": ranges}, separators=(",", ":")).encode()
        with open(path, "wb") as f:
            f.write(PACK_MAGIC + struct.pack("<Q", len(head)) + head)
            for d in blobs:
                f.write(d)

    def _load_pack(self, path: Path) -> dict:
        with open(path, "rb") as f:
            if f.read(8) != PACK_MAGIC:
                raise RuntimeError(f"{path} is not a range pack")
            (n,) = struct.unpack("<Q", f.read(8))
            meta = json.loads(f.read(n))
            for s, ln in meta["ranges"]:
                self._insert(int(s), f.read(int(ln)))
        return meta


# ------------------------------------------------------------------ reading a sub-band

def open_h5(fileobj):
    import h5py
    import hdf5plugin  # noqa: F401  (registers the bitshuffle filter 32008)
    return h5py.File(fileobj, "r")


def header(h5) -> dict:
    a = h5["data"].attrs
    out = {}
    for k in ("fch1", "foff", "nchans", "tsamp", "tstart", "source_name", "src_raj", "src_dej", "telescope_id"):
        v = a.get(k)
        if isinstance(v, bytes):
            v = v.decode()
        elif isinstance(v, np.generic):
            v = v.item()
        out[k] = v
    out["shape"] = list(h5["data"].shape)
    out["chunks"] = list(h5["data"].chunks or [])
    return out


NODE_FETCH = 8192   # bytes fetched per B-tree node (a node of 2K = 64 entries of a rank-3 dataset is 3136 bytes)


def _parse_node(buf: bytes, rank: int) -> tuple[int, list[tuple[int, int, tuple]]]:
    """(level, [(child address, chunk size, chunk offsets)]) of an HDF5 version-1 B-tree node of type 1 (chunks)."""
    if buf[:4] != b"TREE" or buf[4] != 1:
        raise RuntimeError("not a version-1 chunk B-tree node")
    level, n = buf[5], struct.unpack_from("<H", buf, 6)[0]
    ksz = 8 + 8 * (rank + 1)
    out, p = [], 24
    for _ in range(n):
        size, _mask = struct.unpack_from("<II", buf, p)
        offs = struct.unpack_from(f"<{rank + 1}Q", buf, p + 8)
        child = struct.unpack_from("<Q", buf, p + ksz)[0]
        out.append((child, size, offs[:rank]))
        p += ksz + 8
    return level, out


def chunk_table(rf: "RangeFile", dset, threads: int = 6) -> list[tuple[int, int, tuple]]:
    """(byte address, stored size, chunk offset) of every chunk, read level by level with parallel requests: the
    root node is found by tracing one h5py chunk lookup, then all nodes of each level are fetched at once (h5py's
    own traversal would fetch the leaves one after another, about 3 s each on the BL server)."""
    rank = len(dset.shape)
    rf.trace = []
    dset.id.get_chunk_info_by_coord((0,) * rank)
    root = None
    for pos in rf.trace:
        head = rf._lookup(pos, 4)
        if head == b"TREE":
            root = pos
            break
    rf.trace = None
    if root is None:
        raise RuntimeError("could not find the chunk B-tree root")
    level_nodes, chunks = [root], []
    while level_nodes:
        rf.prefetch([(a, min(rf.size, a + NODE_FETCH)) for a in level_nodes], threads=threads)
        nxt = []
        for a in level_nodes:
            lvl, ents = _parse_node(rf._lookup(a, min(NODE_FETCH, rf.size - a)), rank)
            if lvl == 0:
                chunks += ents
            else:
                nxt += [c for c, _, _ in ents]
        level_nodes = nxt
    return sorted(chunks, key=lambda c: c[0])


def chunk_ranges(chunks, c0: int, c1: int, width: int, gap: int = 0) -> list[tuple[int, int]]:
    """Byte ranges holding every chunk that overlaps channels [c0, c1), merged where adjacent (or within gap)."""
    spans = sorted((a, a + size) for a, size, off in chunks if off[-1] < c1 and off[-1] + width > c0)
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def read_subband(rf: RangeFile, c0: int | None = None, c1: int | None = None, threads: int = 6,
                 part_of=None) -> tuple[np.ndarray, dict, tuple]:
    """(power array (n_spectra, c1 - c0), header, (c0, c1)) of one 0002 file, downloading only the chunks needed.
    part_of(header) -> (c0, c1) may give the channel window from the file's own header."""
    with open_h5(rf) as h5:
        hdr = header(h5)
        d = h5["data"]
        if part_of is not None:
            c0, c1 = part_of(hdr)
        if not rf.offline:
            table = chunk_table(rf, d, threads=threads)
            rf.prefetch(chunk_ranges(table, c0, c1, d.chunks[-1]), threads=threads)
        arr = np.asarray(d[:, 0, c0:c1], dtype=np.float32)
    return arr, hdr, (c0, c1)


def md5_of(path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
