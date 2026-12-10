"""Build the scan list (scans.csv) and the shard keys of the BL negative-DM pulse search.

Sample: the GBT L-band and S-band target tables of Price et al. 2020 (AJ 159, 86; arXiv:1906.07750; tables
TABLE_l_band.out and TABLE_s_band.out of the arXiv source, copied to targets_price2020.csv with name, band,
session MJD, RA, Dec, spectral type, distance). For each row the BL open-data API is asked for the target's files;
a scan enters the search if it is a 0001 product (`*.gpuspec.8.0001.h5` or `*.0001.fil`) of that exact target
name (ON scans only: OFF pointings carry other names) at the row's band and within 1 day of its session MJD.

Pulsar diagnostic scans (target names starting PSR or DIAG_PSR, any session) at L and S band form the positive
control list (psr_scans.csv).

    python catalog.py targets PRICE_SRC_DIR      # write targets_price2020.csv from the arXiv source tables
    python catalog.py scans                      # query the API, write scans.csv (about 1900 API calls)
    python catalog.py pulsars                    # write psr_scans.csv
    python catalog.py keys                       # print shard keys and sizes (keys.txt, shard_sizes.json)
"""
from __future__ import annotations

import csv
import json
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bldata

HERE = Path(__file__).resolve().parent
BANDS = {"L": (1300.0, 1700.0), "S": (1900.0, 2700.0)}   # allowed file centre frequency (MHz)
SEG_BYTES = 400e6       # a scan is cut into ceil(size / SEG_BYTES) time segments (shards); see preregistration.md
SCAN_COLUMNS = ["scan", "target", "band", "mjd", "ra", "dec", "dist_pc", "sptype", "size", "n_seg", "md5", "url"]


def band_of(cf: float) -> str | None:
    for b, (lo, hi) in BANDS.items():
        if lo <= cf <= hi:
            return b
    return None


def is_0001(url: str) -> bool:
    """A spliced (full-band) 0001 product. Per-node files (blcNN_guppi_..., one 187.5 MHz slice each) are not used."""
    name = url.rsplit("/", 1)[-1]
    return name.startswith("spliced_") and (name.endswith(".0001.h5") or name.endswith(".0001.fil"))


def n_seg(size: int) -> int:
    return max(1, math.ceil(int(size) / SEG_BYTES))


def write_targets(src: Path) -> None:
    rows = []
    for band, fn in (("L", "TABLE_l_band.out"), ("S", "TABLE_s_band.out")):
        for line in (Path(src) / fn).read_text(encoding="utf-8").splitlines():
            f = [x.strip() for x in line.replace("\\\\", "").split("&")]
            if len(f) < 6 or not f[0]:
                continue
            rows.append({"target": f[0], "band": band, "mjd": f[1], "ra_hms": f[2], "dec_dms": f[3],
                         "sptype": f[4], "dist_pc": f[5], "notes": f[6] if len(f) > 6 else ""})
    with open(HERE / "targets_price2020.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} target rows")


def read_targets() -> list[dict]:
    with open(HERE / "targets_price2020.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _files(name: str) -> tuple[str, list[dict]]:
    try:
        return name, bldata.api_query_files(name)
    except Exception as e:   # noqa: BLE001 - recorded and retried by the caller
        return name, [{"error": str(e)}]


def query_all(names: list[str], cache: Path, threads: int = 6) -> dict:
    """API answers per target name, cached in `cache` (one JSON file) so a rerun only asks for missing names."""
    got = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    todo = [n for n in sorted(set(names)) if n not in got or (got[n] and "error" in got[n][0])]
    with ThreadPoolExecutor(max_workers=threads) as ex:
        for i, (n, files) in enumerate(ex.map(_files, todo)):
            got[n] = files
            if i % 50 == 0:
                cache.write_text(json.dumps(got), encoding="utf-8")
                print(f"  {i}/{len(todo)} targets queried", file=sys.stderr)
    cache.write_text(json.dumps(got), encoding="utf-8")
    return got


def scan_id(url: str) -> str:
    """Short stable scan id from the file name: <mjd day>_<seconds>_<scan number>, e.g. 57457_48006_0003."""
    m = re.search(r"guppi_(\d{5})_(\d{5})_.*_(\d{4})\.gpuspec", url) or re.search(r"(\d{5})_(\d{5})_.*_(\d{4})", url)
    if not m:
        raise ValueError(f"cannot make a scan id from {url}")
    return f"{m.group(1)}_{m.group(2)}_{m.group(3)}"


def build_scans(cache: Path) -> list[dict]:
    targets = read_targets()
    api = query_all([t["target"] for t in targets], cache)
    scans, missing = {}, []
    for t in targets:
        found = 0
        for f in api.get(t["target"]) or []:
            if "error" in f or f.get("target") != t["target"] or f.get("telescope") != "GBT":
                continue
            if not is_0001(f["url"]) or band_of(float(f["center_freq"])) != t["band"]:
                continue
            if abs(float(f["mjd"]) - float(t["mjd"])) > 1.0:
                continue
            sid = scan_id(f["url"])
            if sid in scans:
                found += 1
                continue
            scans[sid] = {"scan": sid, "target": t["target"], "band": t["band"], "mjd": f"{float(f['mjd']):.6f}",
                          "ra": f"{float(f['ra']):.5f}", "dec": f"{float(f['decl']):.5f}",
                          "dist_pc": t["dist_pc"], "sptype": t["sptype"], "size": int(f["size"]), "n_seg": n_seg(f["size"]),
                          "md5": f["md5sum"], "url": f["url"]}
            found += 1
        if not found:
            missing.append(f"{t['target']} {t['band']} {t['mjd']}")
    out = sorted(scans.values(), key=lambda r: r["scan"])
    with open(HERE / "scans.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=SCAN_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "scans_missing.txt").write_text("\n".join(missing) + "\n", encoding="utf-8")
    print(f"{len(out)} scans ({sum(r['band'] == 'L' for r in out)} L, {sum(r['band'] == 'S' for r in out)} S); "
          f"{len(missing)} table rows without a 0001 file", file=sys.stderr)
    return out


def build_pulsars(cache: Path) -> list[dict]:
    names = [n for n in bldata.api_list_targets() if re.match(r"^(DIAG_)?PSR", n or "")]
    api = query_all(names, cache)
    rows = {}
    for n in names:
        for f in api.get(n) or []:
            if "error" in f or f.get("telescope") != "GBT" or not is_0001(f["url"]):
                continue
            b = band_of(float(f["center_freq"]))
            if b is None:
                continue
            sid = scan_id(f["url"])
            rows[sid] = {"scan": sid, "target": n, "band": b, "mjd": f"{float(f['mjd']):.6f}",
                         "ra": f"{float(f['ra']):.5f}", "dec": f"{float(f['decl']):.5f}", "dist_pc": "",
                         "sptype": "pulsar", "size": int(f["size"]), "n_seg": n_seg(f["size"]), "md5": f["md5sum"], "url": f["url"]}
    out = sorted(rows.values(), key=lambda r: r["scan"])
    with open(HERE / "psr_scans.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=SCAN_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"{len(names)} pulsar target names, {len(out)} L/S-band 0001 scans", file=sys.stderr)
    return out


def read_scans(path: Path | None = None) -> dict:
    out = {}
    for p in ([path] if path else [HERE / "scans.csv", HERE / "psr_scans.csv"]):
        if p.exists():
            with open(p, newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    out[r["scan"]] = r
    return out


def shard_keys(scans: dict) -> list[tuple[str, float]]:
    """(key, MB downloaded, with 4% for the padding) for every segment of every scan. Key: bl<scan id>-<segment>, e.g. bl57457_48006_0003-1."""
    out = []
    for sid, r in sorted(scans.items()):
        n = int(r["n_seg"])
        for k in range(n):
            out.append((f"bl{sid}-{k}", round(int(r["size"]) / n / 1e6 * 1.04, 1)))
    return out


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    cache = HERE / "dev" / "api_cache.json"
    cache.parent.mkdir(exist_ok=True)
    if argv[0] == "targets":
        write_targets(Path(argv[1]))
    elif argv[0] == "scans":
        build_scans(cache)
    elif argv[0] == "pulsars":
        build_pulsars(HERE / "dev" / "api_cache_psr.json")
    elif argv[0] == "keys":
        scans = read_scans(HERE / "scans.csv")
        keys = shard_keys(scans)
        (HERE / "keys.txt").write_text("\n".join(k for k, _ in keys) + "\n", encoding="utf-8")
        (HERE / "shard_sizes.json").write_text(json.dumps(dict(keys), separators=(",", ":")) + "\n",
                                               encoding="utf-8")
        print(f"{len(keys)} shards, {sum(s for _, s in keys) / 1e6:.2f} TB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
