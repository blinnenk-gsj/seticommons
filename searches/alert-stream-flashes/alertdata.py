"""Data access for the alert-stream search: the ZTF public alert archive (University of Washington / ZTF).

https://ztf.uw.edu/alerts/public/ holds one gzipped tar file per UTC night, ztf_public_YYYYMMDD.tar.gz, with every
public ZTF alert of that night as one Avro file (checked 2026-12-09: 3097 nights from 2018-06-01 to 2026-12-09,
2330 of them non-empty, 20.5 TB; median non-empty night 6.5 GB, largest about 22 GB). No account is needed. Each
alert holds the triggering detection (`candidate`), 30 days of earlier detections and upper limits
(`prv_candidates`), three 63x63 image cutouts (about 40 kB of the ~60 kB packet), and, from schema 4.02 (first
night 2023-10-17), 30 days of forced photometry at the alert position in every band (`fp_hists`).

A shard is one night (key ztfa-YYYYMMDD). A gzip stream cannot be read from the middle, so the whole tar file is
downloaded; it is streamed (never written to disk) and each alert is cut down at once to the compact record the
pipeline needs (`compact`, no cutouts). `--save-input DIR` keeps the compact records of a night as
DIR/<key>.jsonl.gz (about 4% of the download) so the shard can be re-run offline with the same digest.

    python alertdata.py nights > nights.txt      # list non-empty nights and sizes from the archive index
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from opensetikit import USER_AGENT   # noqa: E402

ARCHIVE = "https://ztf.uw.edu/alerts/public/"
KEY = re.compile(r"^ztfa-(\d{8})$")
FP_SCHEMA_FIRST_NIGHT = "20231017"   # first night whose alerts carry fp_hists (schema 4.02), checked 2026-12-09

CAND_FIELDS = ["candid", "jd", "fid", "pid", "field", "rcid", "programid", "ra", "dec", "xpos", "ypos", "magpsf",
               "sigmapsf", "diffmaglim", "isdiffpos", "rb", "drb", "nbad", "fwhm", "elong", "magzpsci", "ssdistnr",
               "ssmagnr", "ssnamenr", "distnr", "magnr", "sgscore1", "distpsnr1", "sgmag1", "srmag1", "neargaia",
               "maggaia", "neargaiabright", "maggaiabright", "ndethist", "ncovhist", "jdstarthist", "tooflag",
               "mindtoedge"]
PRV_FIELDS = ["candid", "jd", "fid", "magpsf", "sigmapsf", "isdiffpos", "rb", "drb", "nbad", "ssdistnr"]
FP_FIELDS = ["jd", "fid", "forcediffimflux", "forcediffimfluxunc", "magzpsci", "procstatus"]


def night_of(key: str) -> str:
    m = KEY.match(key)
    if not m:
        raise ValueError(f"shard key {key!r} is not ztfa-YYYYMMDD")
    return m.group(1)


def night_url(key: str) -> str:
    return f"{ARCHIVE}ztf_public_{night_of(key)}.tar.gz"


def compact(a: dict) -> dict:
    """The fields the pipeline uses from one alert packet (no cutouts; forced photometry of the alert's own
    field and quadrant only)."""
    c = a["candidate"]
    out = {"objectId": a["objectId"], "schemavsn": a.get("schemavsn"),
           "c": {k: c.get(k) for k in CAND_FIELDS},
           "prv": [{k: p.get(k) for k in PRV_FIELDS} for p in (a.get("prv_candidates") or []) if p.get("candid")],
           # forced photometry from the alert's own quadrant only (one reference image for every point)
           "fp": [{k: f.get(k) for k in FP_FIELDS} for f in (a.get("fp_hists") or [])
                  if f.get("field") == c.get("field") and f.get("rcid") == c.get("rcid")]}
    return out


class _Counter:
    """File-like wrapper that counts the bytes read from an HTTP response."""

    def __init__(self, f):
        self.f, self.n = f, 0

    def read(self, n=-1):
        b = self.f.read(n)
        self.n += len(b)
        return b


def _size(url: str, timeout: float = 60) -> int:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return int(r.headers["Content-Length"])


def download_parallel(url: str, path: Path, threads: int = 4, piece: int = 16 << 20, timeout: float = 120) -> int:
    """Download url to path with `threads` parallel HTTP range requests (pieces of 16 MB, each retried)."""
    from concurrent.futures import ThreadPoolExecutor
    size = _size(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)

    def get(start):
        end = min(start + piece, size) - 1
        for attempt in range(6):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = r.read()
                if len(data) != end - start + 1:
                    raise OSError(f"short read {len(data)} of {end - start + 1}")
                with open(path, "r+b") as f:
                    f.seek(start)
                    f.write(data)
                return len(data)
            except (urllib.error.URLError, OSError):
                if attempt == 5:
                    raise
                time.sleep(10 * (attempt + 1))

    with ThreadPoolExecutor(threads) as ex:
        return sum(ex.map(get, range(0, size, piece)))


def iter_night(key: str, stats: dict, retries: int = 3, timeout: float = 120, log=print, parallel: int = 0,
               tmpdir=None):
    """Yield the compact alerts of one night as the tar file is read (memory stays small). stats is filled with
    bytes downloaded, members, alerts, unreadable members and seconds when the night is done.
    parallel=0 streams one connection without touching the disk; parallel=N downloads the tar file to tmpdir with
    N range requests first (needs disk for the whole night, deleted afterwards). Both give the same alerts.
    If the download fails part-way, the night is read again from the start: alerts already yielded are yielded
    again, so a consumer must keep alerts by candid (search.run_shard does)."""
    import fastavro
    url = night_url(key)
    last = None
    for attempt in range(retries + 1):
        t0 = time.time()
        bad = members = n = 0
        tmp = None
        try:
            if parallel:
                tmp = Path(tmpdir or ".") / f".{key}.tar.gz.part"
                nbytes = download_parallel(url, tmp, parallel, timeout=timeout)
                src = open(tmp, "rb")
            else:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                src = urllib.request.urlopen(req, timeout=timeout)
            with src as r:
                cnt = _Counter(r)
                with tarfile.open(fileobj=cnt, mode="r|gz") as tf:
                    for m in tf:
                        if not m.isfile() or not m.name.endswith(".avro"):
                            continue
                        members += 1
                        f = tf.extractfile(m)
                        try:
                            recs = [compact(x) for x in fastavro.reader(f)]
                        except Exception:   # noqa: BLE001 - a corrupt member is counted, not fatal
                            bad += 1
                            continue
                        for x in recs:
                            n += 1
                            yield x
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            stats.update({"bytes": nbytes if parallel else cnt.n, "members": members, "alerts": n,
                          "bad_members": bad, "seconds": round(time.time() - t0, 1), "url": url})
            return
        except (urllib.error.URLError, OSError, tarfile.ReadError, EOFError) as e:
            last = e
            if tmp is not None:
                tmp.unlink(missing_ok=True)
            log(f"download of {url} failed ({e}); retry {attempt + 1}/{retries}")
            time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"could not read {url}: {last}")


def stream_night(key: str, **kw) -> tuple[list[dict], dict]:
    """The whole night as a list (deduplicated by candid, sorted), with the stats. For small nights and tools."""
    stats: dict = {}
    seen = {}
    for x in iter_night(key, stats, **kw):
        seen[x["c"]["candid"]] = x
    return [seen[k] for k in sorted(seen)], stats


class CompactWriter:
    """Write compact alerts one by one to DIR/<key>.jsonl.gz (gzip with a fixed header time)."""

    def __init__(self, path):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        self.f = gzip.GzipFile(p, "wb", mtime=0)

    def write(self, a: dict) -> None:
        self.f.write((json.dumps(a, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8"))

    def close(self) -> None:
        self.f.close()


def save_compact(path, alerts) -> None:
    w = CompactWriter(path)
    for a in alerts:
        w.write(a)
    w.close()


def iter_compact(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def load_compact(path) -> list[dict]:
    return list(iter_compact(path))


def list_nights(min_mb: float = 1.0) -> dict[str, float]:
    """{key: size in MB} for every night in the archive index larger than min_mb (empty nights are 74 bytes)."""
    req = urllib.request.Request(ARCHIVE, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        html = r.read().decode("utf-8", "replace")
    rows = re.findall(r'href="ztf_public_(\d{8})\.tar\.gz".*?indexcolsize">\s*([^<]*?)\s*<', html)
    mult = {"K": 1e-3, "M": 1.0, "G": 1e3, "T": 1e6}
    out = {}
    for night, size in rows:
        mb = float(size[:-1]) * mult[size[-1]] if size and size[-1] in mult else float(size or 0) / 1e6
        if mb > min_mb:
            out[f"ztfa-{night}"] = round(mb, 1)
    return dict(sorted(out.items()))


if __name__ == "__main__":
    if sys.argv[1:2] == ["nights"]:
        for k, v in list_nights().items():
            print(k, v)
    else:
        print(__doc__)
