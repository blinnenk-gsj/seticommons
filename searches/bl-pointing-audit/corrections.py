"""Per-file declination corrections for the Breakthrough Listen open-data records, from the pointing audit.

Reads the audit's cached file records (cache/files.json.gz) and its per-pointing results (results/pointings.csv)
and writes results/position_corrections.csv.gz: one row per GBT or Parkes file record with a negative declination
that the audit could check, with

    url, telescope, target, mjd, dec_recorded, dec_corrected, mechanism, basis

* mechanism "none": the record was checked against the star and is correct (dec_corrected = dec_recorded).
* mechanism A / B / F: the record carries that sign-conversion error; dec_corrected undoes it.
* dec_corrected empty: the record is known to be wrong or cannot be checked (undecoded packed values, unexplained
  offsets, OFF scans of sign-lost cadences); users should not trust its position.

basis: "on_star" (the file belongs to an ON pointing whose star was resolved) or "same_cadence" (the file belongs
to a pointing of the same telescope within 1.5 h whose target name is the star's name plus a suffix such as _OFF,
_R or _B2: the same conversion applied to it). Files outside both are not listed; WINDOWS gives, per telescope, the
MJD range in which the audit found conversion errors, so a user can tell an unchecked southern record from one in a
period without errors.

Usage: python corrections.py   (after audit.py has filled cache/ and results/)
"""
from __future__ import annotations

import bisect
import collections
import csv
import gzip
import io
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE, RESULTS = HERE / "cache", HERE / "results"
CADENCE_D = 1.5 / 24
TELESCOPES = ("GBT", "Parkes")
MECH = {"A_sign_on_degrees_decimal": "A", "B_sign_on_degrees_packed": "B", "F_sign_lost": "F"}


def invert(rec: float, mech: str) -> float | None:
    """True declination that mechanism `mech` turns into the recorded value `rec` (None if not invertible)."""
    if mech == "A":                     # rec = -d + f  ->  -(d + f)
        d = math.ceil(-rec - 1e-12)
        return -(d + (rec + d)) if d >= 1 else None
    if mech == "B":                     # rec = -(d + 0.677778 - f)  ->  -(d + f)
        a = -rec
        d = math.ceil(a - 0.677778 - 1e-12)
        return -(d + (d + 0.677778 - a)) if d >= 1 else None
    if mech == "F":
        return -abs(rec)
    return None


def same_cadence(name: str, base: str) -> bool:
    n, b = name.strip().upper(), base.strip().upper()
    return n == b or (n.startswith(b) and n[len(b)] in "_-" or n.startswith(b + "OFF"))


def main() -> None:
    files = json.loads(gzip.decompress((CACHE / "files.json.gz").read_bytes()))
    by_tel = collections.defaultdict(list)
    for f in files:
        if f.get("telescope") in TELESCOPES and f.get("mjd") is not None and f.get("decl") is not None:
            by_tel[f["telescope"]].append(f)
    idx = {}
    for t, v in by_tel.items():
        v.sort(key=lambda f: f["mjd"])
        idx[t] = (v, [f["mjd"] for f in v])

    ons = [r for r in csv.DictReader(open(RESULTS / "pointings.csv", encoding="utf-8"))
           if r["telescope"] in TELESCOPES and float(r["star_dec"]) < 0]
    decided = collections.defaultdict(set)      # url -> {(dec_corrected or None, mechanism, basis)}
    windows = collections.defaultdict(list)
    for p in ons:
        fam = p["error_family"]
        mech = MECH.get(fam, "none" if fam == "" else "unknown")
        if mech in "ABF":
            windows[p["telescope"]].append(float(p["mjd"]))
        lst, mj = idx[p["telescope"]]
        m0, m1 = float(p["mjd"]), float(p["mjd_last"])
        base = p["target"][:-2] if p["target"].upper().endswith("_S") else p["target"]
        for f in lst[bisect.bisect_left(mj, m0 - CADENCE_D):bisect.bisect_right(mj, m1 + CADENCE_D)]:
            if f["decl"] >= 0 and not (mech == "F" and f["decl"] > 0):
                continue
            own = ((f["target"] or "").strip().upper() == p["target"].strip().upper() and m0 - 1e-4 <= f["mjd"] <= m1 + 1e-4
                   and abs(f["decl"] - float(p["dec"])) < 1 / 60 and abs(f["ra"] - float(p["ra"])) * math.cos(math.radians(f["decl"])) < 1 / 60)
            if not own and not same_cadence(f["target"] or "", base):
                continue
            basis = "on_star" if own else "same_cadence"
            if mech == "none":
                # a correct ON says nothing about the OFFs: mechanism A or B leaves declinations whose arcminutes
                # are near 0' (A) or 20' (B) almost unchanged, but not the OFF 0.5 deg away
                if own:
                    decided[f["url"]].add((f["decl"], "none", basis))
                continue
            if mech == "unknown" or (mech == "F" and not own):
                decided[f["url"]].add((None, mech if mech == "F" else "unknown", basis))
                continue
            decided[f["url"]].add((invert(f["decl"], mech), mech, basis))

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["url", "telescope", "target", "mjd", "dec_recorded", "dec_corrected", "mechanism", "basis"])
    rec = {f["url"]: f for v in by_tel.values() for f in v}
    counts = collections.Counter()
    for url in sorted(decided):
        opts = decided[url]
        if any(b == "on_star" for *_, b in opts):
            opts = {o for o in opts if o[2] == "on_star"}
        if len({(round(d, 6) if d is not None else None, m) for d, m, _ in opts}) > 1:
            opts = {(None, "conflict", "on_star" if any(b == "on_star" for *_, b in opts) else "same_cadence")}
        d, m, b = sorted(opts, key=lambda o: o[2] != "on_star")[0]
        if m in "AB" and d is None:
            m = "unknown"
        f = rec[url]
        counts[f"{f['telescope']}|{m}|{b}"] += 1
        w.writerow([url, f["telescope"], f["target"], f"{f['mjd']:.6f}", repr(f["decl"]),
                    "" if d is None else f"{d:.7f}", m, b])
    with gzip.GzipFile(RESULTS / "position_corrections.csv.gz", "wb", mtime=0) as g:
        g.write(out.getvalue().encode("utf-8"))
    win = {t: [round(min(v) - 1, 1), round(max(v) + 1, 1)] for t, v in sorted(windows.items())}
    (RESULTS / "position_corrections_summary.json").write_text(
        json.dumps({"windows_mjd": win, "counts": dict(sorted(counts.items()))}, indent=1), encoding="utf-8")
    print(json.dumps({"windows_mjd": win, "counts": dict(sorted(counts.items()))}, indent=1))


if __name__ == "__main__":
    main()
