"""Enumerate the search's cadences and shards from the Breakthrough Listen open-data API.

The API needs a target name and matches it as a prefix; one answer holds at most 10,000 files. So this script
asks for every star-name prefix of the pre-registered sample (STAR_PREFIXES), with file-types=HDF5, and splits a
prefix into ten longer ones (one more character, 0-9 or A-Z) whenever an answer comes back full. It keeps only
GBT gpuspec.0002.h5 rows, groups them into ON-OFF cadences (bldata.cadences_from_rows) and writes

    catalog/rows_0002.json   every GBT 0002 HDF5 row seen (url, md5, size, target, mjd, ...)
    cadences.json            cadence id -> {target, band, files (6 x url, md5, size, mjd), ...}
    plan.json shard list     via --plan: the "shards" keys (cadence x 187.5-MHz part), spec null

    python make_shards.py --prefixes HIP GJ ... [--threads 2]   # queries the API (20-90 s per query)
    python make_shards.py --from-rows catalog/rows_0002.json     # rebuild cadences.json offline

Each API query takes 20-90 s however small its answer, so the full enumeration is a few hours of queries; it
is run once by the maintainers and cadences.json is committed with the pipeline (it is part of MANIFEST.json).
"""
from __future__ import annotations

import argparse
import json
import string
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bldata  # noqa: E402

# ON targets of the sample: catalogued nearby and planet-host stars observed with the GBT (no galaxies,
# calibrators, pulsars, survey grids or solar-system objects)
STAR_PREFIXES = ("HIP", "GJ", "HD", "LHS", "LTT", "NLTT", "TIC", "KEPLER", "KIC", "TYC", "BD+", "HR", "LP",
                 "PROXCEN", "ALPHACEN")
CAP = 10000
BANDS_SEARCHED = ("L", "S")


def query_prefix(prefix: str, log) -> list[dict]:
    url = f"{bldata.API}/query-files?target={bldata.urllib.parse.quote(prefix)}&file-types=HDF5"
    t0 = time.time()
    body, _ = bldata._get(url, timeout=1800.0)
    d = json.loads(body)
    rows = d.get("data", []) if isinstance(d, dict) else []
    log(f"{prefix}: {len(rows)} rows, {time.time() - t0:.0f} s")
    return rows


def enumerate_prefixes(prefixes, threads: int, log) -> list[dict]:
    todo, rows = list(prefixes), {}
    alphabet = string.digits + string.ascii_uppercase + "-+"   # not "_" or "%": the API matches with SQL LIKE
    while todo:
        batch, todo = todo, []
        with ThreadPoolExecutor(max_workers=threads) as ex:
            for p, rs in zip(batch, ex.map(lambda p: query_prefix(p, log), batch)):
                if len(rs) >= CAP:
                    todo += [p + c for c in alphabet]
                    log(f"{p}: answer full, splitting")
                for r in rs:
                    if ".gpuspec.0002.h5" in (r.get("url") or "") and r.get("telescope") == "GBT":
                        rows[r["url"]] = r
    return sorted(rows.values(), key=lambda r: r["url"])


def is_star(name: str) -> bool:
    return any((name or "").upper().startswith(p) for p in STAR_PREFIXES)


def layout_key(cad: dict) -> str:
    """Files of one band, node set and centre frequency share a channel layout (nchans, chunk width)."""
    node = cad["files"][0]["url"].split("/")[-1].split("_guppi")[0].replace("spliced_", "")
    return f"{cad['band']}|{node}|{cad['center_freq']}"


def probe_layouts(cads: list[dict], known: dict, log) -> dict:
    """nchans, chunk width, fch1 and foff of one file per layout key, read from its HDF5 header by range requests."""
    out = dict(known)
    for c in cads:
        k = layout_key(c)
        if k in out:
            continue
        f = c["files"][0]
        rf = bldata.RangeFile(f["url"], f["size"])
        with bldata.open_h5(rf) as h5:
            h = bldata.header(h5)
        out[k] = {"nchans": int(h["nchans"]), "chunk": int(h["chunks"][-1]), "fch1": h["fch1"], "foff": h["foff"],
                  "nspec": int(h["shape"][0]), "probe": f["url"]}
        log(f"layout {k}: {out[k]}")
    return out


def parts_of(cad: dict, layouts: dict) -> list[int]:
    """Parts of a cadence (search.part_window) that overlap the analysed frequency ranges of its band."""
    import search
    lay = layouts[layout_key(cad)]
    return [p for p in range(search.n_parts(lay["nchans"], lay["chunk"])) if search.part_overlaps_band(p, lay, cad["band"])]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--prefixes", nargs="*", default=list(STAR_PREFIXES))
    ap.add_argument("--from-rows", help="rebuild from a saved rows file instead of querying the API")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--out", default=str(HERE))
    a = ap.parse_args(argv)
    out = Path(a.out)
    (out / "catalog").mkdir(parents=True, exist_ok=True)
    log = lambda s: print(time.strftime("%H:%M:%S"), s, flush=True)   # noqa: E731
    if a.from_rows:
        rows = json.loads(Path(a.from_rows).read_text(encoding="utf-8"))
    else:
        rows = enumerate_prefixes(a.prefixes, a.threads, log)
        (out / "catalog" / "rows_0002.json").write_text(json.dumps(rows, indent=0) + "\n", encoding="utf-8")
    cads = [c for c in bldata.cadences_from_rows(rows) if c["band"] in BANDS_SEARCHED and is_star(c["target"])]
    table = {c["cadence"]: c for c in cads}
    if len(table) != len(cads):
        raise SystemExit("duplicate cadence ids")
    (out / "cadences.json").write_text(json.dumps(table, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    lay_path = out / "catalog" / "layouts.json"
    known = json.loads(lay_path.read_text(encoding="utf-8")) if lay_path.exists() else {}
    layouts = probe_layouts(cads, known, log)
    lay_path.write_text(json.dumps(layouts, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for c in cads:
        lay = layouts[layout_key(c)]
        c["nchans"], c["chunk"] = lay["nchans"], lay["chunk"]
    (out / "cadences.json").write_text(json.dumps(table, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    keys = sorted(bldata.shard_key(c, p) for c in cads for p in parts_of(c, layouts))
    gb = sum(f["size"] for c in cads for f in c["files"]) / 1e9
    log(f"{len(rows)} GBT 0002 rows, {len(cads)} cadences of {len({c['target'] for c in cads})} stars "
        f"(L {sum(c['band'] == 'L' for c in cads)}, S {sum(c['band'] == 'S' for c in cads)}), {len(keys)} shards, "
        f"{gb:.0f} GB of 0002 files")
    (out / "catalog" / "shard_keys.json").write_text(json.dumps(keys) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
