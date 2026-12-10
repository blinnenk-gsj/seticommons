"""Data access for the Breakthrough Listen negative-DM pulse search: the BL open-data API and 0001 product files.

The Breakthrough Listen (BL) open archive serves Green Bank Telescope (GBT) spectrometer products as HDF5 or
SIGPROC filterbank files (checked 2026-12-09):

* API: http://seti.berkeley.edu/opendata/api/query-files?target=<name> returns, for every file of a target,
  url, size, md5sum, mjd, center_freq, ra, decl and file_type. (HTTPS on seti.berkeley.edu had an expired
  certificate on 2026-12-06, so the API is read over plain HTTP; the files themselves are on
  https://bldata.berkeley.edu, which answers HTTP range requests.)
* The 0001 product ("high time resolution": 366 kHz channels, 349.5 us samples) of a GBT L-band scan is one
  1.0-1.3 GB HDF5 file, shape (n_time, 1, 2048) uint8, chunked (2048, 1, 512) and compressed with the bitshuffle
  filter (HDF5 filter 32008, LZ4). Chunks are stored in time order, four frequency chunks per 2048-sample time
  row, with the HDF5 chunk B-tree (version 1) nodes interleaved with the data.

So a shard (one time segment of one scan) needs only: the first 64 kB of the file (attributes, the dataset's
object header and the B-tree root), the B-tree leaves that cover the segment (a few kB each), and one contiguous
byte range holding the segment's chunks, fetched as parallel range requests. Chunks are decoded here (LZ4 blocks,
then bit-unshuffle) with numpy and the `lz4` package, so h5py is used only to read the file's attributes.

Everything here is deterministic: the same byte range gives the same uint8 array.
"""
from __future__ import annotations

import http.client
import io
import json
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

USER_AGENT = "SETICommons-kit"
API = "http://seti.berkeley.edu/opendata/api/"
HEAD_BYTES = 1 << 16
CHUNK_T = 2048            # time samples per HDF5 chunk row (checked on every file; asserted when read)
BITSHUFFLE = 32008
_STATS = {"bytes": 0, "requests": 0}


# ------------------------------------------------------------------ HTTP

def http_get(url: str, start: int | None = None, end: int | None = None, retries: int = 8,
             timeout: float = 120) -> bytes:
    """GET url (bytes start..end inclusive when given), retrying on network errors, 429 and 5xx."""
    headers = {"User-Agent": USER_AGENT}
    if start is not None:
        headers["Range"] = f"bytes={start}-{end}"
    delay = 2.0
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                data = r.read()
            if start is not None and len(data) != end - start + 1:
                raise IOError(f"short range read {len(data)} != {end - start + 1}")
            _STATS["bytes"] += len(data)
            _STATS["requests"] += 1
            return data
        except urllib.error.HTTPError as e:
            if e.code not in (408, 429, 500, 502, 503, 504) or attempt == retries - 1:
                raise
        except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError):
            if attempt == retries - 1:
                raise
        time.sleep(delay)
        delay *= 2
    raise RuntimeError("unreachable")


def _fetch_pieces(url: str, pieces: list, threads: int, parts_dir: Path | None) -> list[bytes]:
    if parts_dir is not None:
        Path(parts_dir).mkdir(parents=True, exist_ok=True)

    def get(ab):
        f = Path(parts_dir) / f"{ab[0]}-{ab[1]}" if parts_dir is not None else None
        if f is not None and f.exists() and f.stat().st_size == ab[1] - ab[0]:
            return f.read_bytes()
        data = http_get(url, ab[0], ab[1] - 1)
        if f is not None:
            f.write_bytes(data)
        return data

    with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
        return list(ex.map(get, pieces))


def fetch_range(url: str, start: int, stop: int, threads: int = 8, piece: int = 4 << 20,
                parts_dir: Path | None = None) -> bytes:
    """Bytes [start, stop) of url, as parallel range requests of `piece` bytes. With parts_dir, finished pieces are
    kept there, so an interrupted download resumes where it stopped."""
    return b"".join(_fetch_pieces(url, [(a, min(stop, a + piece)) for a in range(start, stop, piece)], threads,
                                  parts_dir))


def fetch_spans(url: str, spans: list, threads: int = 8, piece: int = 4 << 20,
                parts_dir: Path | None = None) -> list[bytes]:
    """Several byte spans [s0, s1) of url, all pieces fetched by one pool of parallel range requests."""
    pieces = [(a, min(s1, a + piece)) for s0, s1 in spans for a in range(s0, s1, piece)]
    data = dict(zip(pieces, _fetch_pieces(url, pieces, threads, parts_dir)))
    return [b"".join(data[p] for p in pieces if s0 <= p[0] < s1) for s0, s1 in spans]


def stats() -> dict:
    return dict(_STATS)


def api_query_files(target: str) -> list[dict]:
    q = urllib.parse.urlencode({"target": target})
    return json.loads(http_get(f"{API}query-files?{q}").decode("utf-8")).get("data") or []


def api_list_targets() -> list[str]:
    return json.loads(http_get(f"{API}list-targets").decode("utf-8"))


# ------------------------------------------------------------------ HDF5 (version-1 object headers, v1 B-trees)

class _Head(io.RawIOBase):
    """The first bytes of a remote file as a seekable file for h5py; reads past them raise."""

    def __init__(self, data: bytes, size: int):
        self.data, self.size, self.pos = data, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def readinto(self, buf):
        n = min(len(buf), self.size - self.pos)
        if n <= 0:
            return 0
        if self.pos + n > len(self.data):
            raise IOError(f"metadata beyond the first {len(self.data)} bytes")
        buf[:n] = self.data[self.pos:self.pos + n]
        self.pos += n
        return n


def _attr(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if hasattr(v, "item") and getattr(v, "shape", None) == ():
        return v.item()
    if hasattr(v, "tolist"):
        return v.tolist()
    return v


def h5_header(head: bytes, size: int) -> dict:
    """Attributes, shape, chunking, filters and the object-header address of /data, from the file's head."""
    import h5py   # only here: the attributes are the one thing read through h5py
    f = h5py.File(io.BufferedReader(_Head(head, size), 4096), "r")
    try:
        d = f["data"]
        attrs = {k: _attr(v) for k, v in d.attrs.items() if k != "DIMENSION_LABELS"}
        info = {"shape": list(d.shape), "chunks": list(d.chunks), "dtype": str(d.dtype),
                "filters": {str(k): list(v) for k, v in d._filters.items()},
                "ohdr": int(h5py.h5g.get_objinfo(f.id, b"data").objno[0]), "attrs": attrs}
    finally:
        f.close()
    return info


def _read(blob: bytes, base: int, addr: int, n: int) -> bytes:
    if addr < base or addr + n > base + len(blob):
        raise KeyError(addr)
    return blob[addr - base:addr - base + n]


def btree_root(head: bytes, ohdr: int) -> tuple[int, int]:
    """(address of the chunk B-tree, dimensionality) from the version-1 object header of /data."""
    ver, _, nmsg, _, hsize = struct.unpack("<BBHII", head[ohdr:ohdr + 12])
    if ver != 1:
        raise ValueError(f"object header version {ver} not supported")
    blocks = [(ohdr + 16, hsize)]
    while blocks:
        p, size = blocks.pop(0)
        end = p + size
        while p + 8 <= end:
            t, sz = struct.unpack("<HH", head[p:p + 4])
            body = head[p + 8:p + 8 + sz]
            if t == 0x0008:   # data layout
                if body[0] != 3 or body[1] != 2:
                    raise ValueError(f"layout version {body[0]} class {body[1]}: expected v3 chunked")
                ndim = body[2]
                return struct.unpack("<Q", body[3:11])[0], ndim
            if t == 0x0010:   # continuation
                a, ln = struct.unpack("<QQ", body[:16])
                blocks.append((a, ln))
            p += 8 + sz
    raise ValueError("no layout message in the object header")


def parse_btree_node(raw: bytes, ndim: int) -> dict:
    """A version-1 B-tree node of chunked raw data: level, and entries (key offsets, chunk size, child address)."""
    if raw[:4] != b"TREE" or raw[4] != 1:
        raise ValueError("not a raw-data B-tree node")
    level, used = raw[5], struct.unpack("<H", raw[6:8])[0]
    ksize = 8 + 8 * ndim
    p = 24
    entries = []
    for _ in range(used):
        csize, fmask = struct.unpack("<II", raw[p:p + 8])
        offs = struct.unpack(f"<{ndim}Q", raw[p + 8:p + ksize])
        child = struct.unpack("<Q", raw[p + ksize:p + ksize + 8])[0]
        entries.append({"size": csize, "mask": fmask, "offset": offs[:-1], "child": child})
        p += ksize + 8
    return {"level": level, "entries": entries}


def node_bytes(ndim: int, k: int = 64) -> int:
    return 24 + (2 * k + 1) * (8 + 8 * ndim) + 2 * k * 8


def chunk_index(url: str, head: bytes, root: int, ndim: int, t0: int, t1: int, threads: int = 8) -> list[dict]:
    """Leaf entries (time offset, freq offset, file address, stored size) of every chunk with time in [t0, t1)."""
    nb = node_bytes(ndim)

    def node(addr):
        try:
            raw = _read(head, 0, addr, nb)
        except KeyError:
            raw = http_get(url, addr, addr + nb - 1)
        return parse_btree_node(raw, ndim)

    level_nodes = [node(root)]
    while level_nodes[0]["level"] > 0:
        want = []
        for nd in level_nodes:
            ents = nd["entries"]
            for i, e in enumerate(ents):
                nxt = ents[i + 1]["offset"][0] if i + 1 < len(ents) else None
                if e["offset"][0] < t1 and (nxt is None or nxt > t0 - CHUNK_T):
                    want.append(e["child"])
        with ThreadPoolExecutor(max_workers=max(1, threads)) as ex:
            level_nodes = list(ex.map(node, want))
    out = []
    for nd in level_nodes:
        for e in nd["entries"]:
            if t0 <= e["offset"][0] < t1:
                if e["mask"] != 0:
                    raise ValueError("a chunk skipped a filter (filter mask != 0)")
                out.append({"t": e["offset"][0], "f": e["offset"][2], "addr": e["child"], "size": e["size"]})
    out.sort(key=lambda c: (c["t"], c["f"]))
    return out


# ------------------------------------------------------------------ bitshuffle + LZ4 chunks

def bitunshuffle(planes: np.ndarray, n: int) -> np.ndarray:
    """Inverse of bitshuffle's bit transpose for 1-byte elements: `planes` holds 8 bit planes of n/8 bytes."""
    bits = np.unpackbits(planes.reshape(8, n // 8), axis=1, bitorder="little")   # (8, n): bit j of element e
    return np.packbits(bits.T, axis=1, bitorder="little").reshape(n)


def decode_bitshuffle_lz4(raw: bytes) -> np.ndarray:
    """One bitshuffle/LZ4-compressed HDF5 chunk of uint8 elements -> flat uint8 array."""
    import lz4.block
    total, bsize = struct.unpack(">QI", raw[:12])
    if bsize == 0:
        bsize = 8192
    out = np.empty(total, dtype=np.uint8)
    p, e = 12, 0
    while total - e >= 8:   # full blocks of bsize elements, then one last block of a multiple of 8
        n = min(bsize, total - e)
        n -= n % 8
        clen = struct.unpack(">I", raw[p:p + 4])[0]
        blk = lz4.block.decompress(raw[p + 4:p + 4 + clen], uncompressed_size=n)
        out[e:e + n] = bitunshuffle(np.frombuffer(blk, dtype=np.uint8), n)
        p += 4 + clen
        e += n
    rest = total - e   # leftover elements (fewer than 8) are stored raw
    if rest:
        out[e:] = np.frombuffer(raw[p:p + rest], dtype=np.uint8)
    return out


# ------------------------------------------------------------------ one segment of one scan

def segment_rows(n_time: int, n_seg: int, k: int, pad: int) -> dict:
    """Samples owned by segment k (by pulse arrival time) and the chunk-aligned range loaded for it."""
    own0, own1 = n_time * k // n_seg, n_time * (k + 1) // n_seg
    lo = max(0, (own0 - pad) // CHUNK_T * CHUNK_T)
    hi = min(n_time, -(-(own1 + pad) // CHUNK_T) * CHUNK_T)
    return {"own0": own0, "own1": own1, "load0": lo, "load1": hi}


def channel_window(fch1: float, foff: float, nchans: int, n_keep: int, f_centre: float) -> list[int]:
    """[i0, i1): the n_keep consecutive stored channels whose centre is nearest f_centre (all if nchans <= n_keep)."""
    if nchans <= n_keep:
        return [0, nchans]
    i0 = int(round((f_centre - fch1) / foff - (n_keep - 1) / 2))
    i0 = min(max(i0, 0), nchans - n_keep)
    return [i0, i0 + n_keep]


def sweep_seconds(fch1: float, foff: float, win: list[int], dm: float) -> float:
    f = sorted([fch1 + win[0] * foff, fch1 + (win[1] - 1) * foff])
    return 4.148808e3 * dm * (1 / f[0] ** 2 - 1 / f[1] ** 2)


def read_h5_segment(url: str, size: int, n_seg: int, k: int, dm_limit: float, n_keep: int, f_centre: float,
                    threads: int = 8, parts_dir: Path | None = None) -> dict:
    """Fetch one time segment of a 0001 HDF5 file: only the frequency chunks that hold the n_keep channels nearest
    f_centre, for the segment's samples plus a margin of the full sweep at dm_limit (+0.4 s) on each side.
    Returns {"meta": ..., "blob": bytes} (blob = the raw byte range from the first to the last needed chunk)."""
    t0 = time.time()
    head = http_get(url, 0, min(size, HEAD_BYTES) - 1)
    hdr = h5_header(head, size)
    if hdr["dtype"] != "uint8" or hdr["chunks"][0] != CHUNK_T or list(hdr["filters"]) != [str(BITSHUFFLE)]:
        raise ValueError(f"unexpected HDF5 layout {hdr['dtype']} {hdr['chunks']} {hdr['filters']}")
    root, ndim = btree_root(head, hdr["ohdr"])
    a = hdr["attrs"]
    tsamp = float(a["tsamp"])
    win = channel_window(float(a["fch1"]), float(a["foff"]), int(hdr["shape"][2]), n_keep, f_centre)
    pad = sweep_seconds(float(a["fch1"]), float(a["foff"]), win, dm_limit) + 0.4
    rows = segment_rows(hdr["shape"][0], n_seg, k, int(np.ceil(pad / tsamp)))
    cf = int(hdr["chunks"][2])
    chunks = [c for c in chunk_index(url, head, root, ndim, rows["load0"], rows["load1"], threads)
              if c["f"] < win[1] and c["f"] + cf > win[0]]
    a0 = min(c["addr"] for c in chunks)
    a1 = max(c["addr"] + c["size"] for c in chunks)
    t_index = time.time() - t0
    # byte spans holding the needed chunks; skipped frequency chunks are not downloaded (gaps under 64 kB, such
    # as B-tree nodes between chunks, are read through)
    spans = []
    for c in sorted(chunks, key=lambda c: c["addr"]):
        if spans and c["addr"] - spans[-1][1] <= (64 << 10):
            spans[-1][1] = max(spans[-1][1], c["addr"] + c["size"])
        else:
            spans.append([c["addr"], c["addr"] + c["size"]])
    parts = fetch_spans(url, spans, threads, parts_dir=parts_dir)
    blob = bytearray()
    for (s0, s1), part in zip(spans, parts):
        for c in chunks:
            if s0 <= c["addr"] < s1:
                c["blob_addr"] = len(blob) + c["addr"] - s0
        blob += part
    for c in chunks:
        c["addr"] = c.pop("blob_addr")
    meta = {"url": url, "file_size": size, "format": "h5", "shape": hdr["shape"], "chunks": hdr["chunks"],
            "attrs": a, "chan_window": win, "segment": {"n_seg": n_seg, "k": k, **rows}, "range": [a0, a1],
            "bytes": len(blob), "chunk_list": chunks, "index_s": round(t_index, 1),
            "fetch_s": round(time.time() - t0 - t_index, 1)}
    return {"meta": meta, "blob": bytes(blob)}


def decode_segment(meta: dict, blob: bytes, ds: int) -> np.ndarray:
    """uint16 array (n_out, n_keep) of the loaded rows summed in groups of `ds` samples over the channel window,
    channel 0 = lowest frequency. Rows are decoded chunk row by chunk row to keep memory small."""
    nchan = int(meta["shape"][2])
    w0, w1 = meta.get("chan_window") or [0, nchan]
    ct, cf = int(meta["chunks"][0]), int(meta["chunks"][2])
    seg = meta["segment"]
    n_rows = seg["load1"] - seg["load0"]
    if ct % ds:
        raise ValueError("downsampling factor must divide the chunk length")
    out = np.zeros((n_rows // ds + 1, w1 - w0), dtype=np.uint16)
    by_t = {}
    for c in meta["chunk_list"]:
        by_t.setdefault(c["t"], []).append(c)
    n_out = 0
    for t in sorted(by_t):
        row = np.zeros((ct, -(-nchan // cf) * cf), dtype=np.uint8)   # edge chunks are stored full size
        for c in by_t[t]:
            flat = decode_bitshuffle_lz4(blob[c["addr"]:c["addr"] + c["size"]])
            row[:, c["f"]:c["f"] + cf] = flat.reshape(ct, cf)
        nt = min(ct, meta["shape"][0] - t)
        nt -= nt % ds
        j = (t - seg["load0"]) // ds
        out[j:j + nt // ds] = row[:nt, w0:w1].reshape(nt // ds, ds, w1 - w0).sum(axis=1, dtype=np.uint16)
        n_out = max(n_out, j + nt // ds)
    out = out[:n_out]
    if float(meta["attrs"]["foff"]) < 0:   # stored highest frequency first
        out = out[:, ::-1]
    return np.ascontiguousarray(out)


# ------------------------------------------------------------------ SIGPROC filterbank (.fil) 0001 files

def parse_sigproc_header(raw: bytes) -> tuple[dict, int]:
    def rstr(p):
        n = struct.unpack("<i", raw[p:p + 4])[0]
        return raw[p + 4:p + 4 + n].decode("ascii", "replace"), p + 4 + n
    s, p = rstr(0)
    if s != "HEADER_START":
        raise ValueError("not a SIGPROC filterbank file")
    ints = {"telescope_id", "machine_id", "data_type", "nchans", "nbits", "nifs", "nbeams", "ibeam", "barycentric"}
    hdr = {}
    while True:
        key, p = rstr(p)
        if key == "HEADER_END":
            return hdr, p
        if key in ("source_name", "rawdatafile"):
            hdr[key], p = rstr(p)
        elif key in ints:
            hdr[key] = struct.unpack("<i", raw[p:p + 4])[0]
            p += 4
        else:
            hdr[key] = struct.unpack("<d", raw[p:p + 8])[0]
            p += 8


def read_fil_segment(url: str, size: int, n_seg: int, k: int, dm_limit: float, n_keep: int, f_centre: float,
                     threads: int = 8, parts_dir: Path | None = None) -> dict:
    """One time segment of an 8-bit SIGPROC filterbank 0001 file (whole spectra; the window is cut on decoding)."""
    t0 = time.time()
    head = http_get(url, 0, min(size, 4096) - 1)
    hdr, hlen = parse_sigproc_header(head)
    if hdr.get("nbits") != 8 or hdr.get("nifs", 1) != 1:
        raise ValueError(f"filterbank with nbits={hdr.get('nbits')} nifs={hdr.get('nifs')} not supported")
    nchan = int(hdr["nchans"])
    n_time = (size - hlen) // nchan
    win = channel_window(float(hdr["fch1"]), float(hdr["foff"]), nchan, n_keep, f_centre)
    pad = sweep_seconds(float(hdr["fch1"]), float(hdr["foff"]), win, dm_limit) + 0.4
    rows = segment_rows(n_time, n_seg, k, int(np.ceil(pad / float(hdr["tsamp"]))))
    a0, a1 = hlen + rows["load0"] * nchan, hlen + rows["load1"] * nchan
    blob = fetch_range(url, a0, a1, threads, parts_dir=parts_dir)
    meta = {"url": url, "file_size": size, "format": "fil", "shape": [n_time, 1, nchan], "chunks": [CHUNK_T, 1, nchan],
            "attrs": hdr, "chan_window": win, "segment": {"n_seg": n_seg, "k": k, **rows}, "range": [a0, a1],
            "bytes": len(blob), "chunk_list": [], "index_s": 0.0, "fetch_s": round(time.time() - t0, 1)}
    return {"meta": meta, "blob": blob}


def decode_fil_segment(meta: dict, blob: bytes, ds: int) -> np.ndarray:
    nchan = int(meta["shape"][2])
    w0, w1 = meta.get("chan_window") or [0, nchan]
    seg = meta["segment"]
    n = (seg["load1"] - seg["load0"]) // ds * ds
    a = np.frombuffer(blob, dtype=np.uint8, count=n * nchan).reshape(n // ds, ds, nchan)[:, :, w0:w1]
    out = a.sum(axis=1, dtype=np.uint16)
    if float(meta["attrs"]["foff"]) < 0:
        out = out[:, ::-1]
    return np.ascontiguousarray(out)


def read_segment(url: str, size: int, n_seg: int, k: int, dm_limit: float, n_keep: int, f_centre: float,
                 threads: int = 8, parts_dir: Path | None = None) -> dict:
    if url.endswith(".h5"):
        return read_h5_segment(url, size, n_seg, k, dm_limit, n_keep, f_centre, threads, parts_dir)
    if url.endswith(".fil"):
        return read_fil_segment(url, size, n_seg, k, dm_limit, n_keep, f_centre, threads, parts_dir)
    raise ValueError(f"unknown file type: {url}")


def decode(meta: dict, blob: bytes, ds: int) -> np.ndarray:
    return decode_segment(meta, blob, ds) if meta["format"] == "h5" else decode_fil_segment(meta, blob, ds)


def save_segment(folder, key: str, seg: dict) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.bin").write_bytes(seg["blob"])
    (folder / f"{key}.meta.json").write_text(json.dumps(seg["meta"], indent=1, sort_keys=True) + "\n",
                                             encoding="utf-8")


def load_segment(folder, key: str) -> dict:
    folder = Path(folder)
    return {"meta": json.loads((folder / f"{key}.meta.json").read_text(encoding="utf-8")),
            "blob": (folder / f"{key}.bin").read_bytes()}
