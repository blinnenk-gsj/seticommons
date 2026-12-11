"""Which published laser searches could have covered each per-star target?  -> seed/ledgers/laser_coverage.csv

None of the three published laser-line searches that the per-star laser tasks cite puts its star list in VizieR,
so this builds the shared lookup from the source each paper names:

  reines2002optical  Reines & Marcy 2002: 577 Keck HIRES stars, "all listed in Nidever et al. (2002)"
                     -> VizieR J/ApJS/141/503 (889 stars). Not in Nidever: not searched. In it: possibly
                     searched (the paper does not say which 577 of the 889).
  fields2025star     Fields & Goodman 2025: one HARPS spectrum each of the 2,821 stars of the Trifonov et al.
                     (2020) HARPS RV database -> VizieR J/A+A/636/A74/list. In it: searched. Not in it: not.
  tellis2017search   Tellis & Marcy 2017: Keck HIRES spectra of 5,600 stars taken by the California Planet
                     Search, Aug 2004 - Mar 2016. Their star list is an online table at the journal, so this
                     counts HIRES object exposures in the Keck Observatory Archive within 40 arcsec of the
                     star in that window. Some: probably searched. None: not searched.

Stars are matched by identifier (HD, HIP, GJ/Gl, BD, LHS, ... via SIMBAD) and, failing that, by J2000 position
within 10 arcsec. Run:  python scripts/build_laser_ledger.py   (public services only; about 10 minutes)
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / "seed" / "targets" / "nearest_stars.csv"
OUT = ROOT / "seed" / "ledgers" / "laser_coverage.csv"
UA = {"User-Agent": "SETICommons-kit"}
SIMBAD = "https://simbad.cfa.harvard.edu/simbad/sim-tap/sync"   # CDS mirror at CfA
VIZIER = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
KOA = "https://koa.ipac.caltech.edu/TAP/sync"
TELLIS_WINDOW = ("2004-08-01", "2016-03-31")
KOA_RADIUS_DEG = 40 / 3600
POS_MATCH_ARCSEC = 10.0


def get(url: str, data: dict | None = None, tries: int = 4) -> str:
    body = urllib.parse.urlencode(data).encode() if data else None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=UA), timeout=120) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:   # noqa: BLE001 - retry any network failure
            if i == tries - 1:
                raise
            print(f"  retry {url[:60]}: {e}", file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def tap(url: str, query: str) -> list[dict]:
    text = get(url, {"request": "doQuery", "lang": "ADQL", "format": "csv", "query": query})
    return list(csv.DictReader(io.StringIO(text)))


def norm(ident: str) -> str:
    """'HD    166' / 'HD 166' -> 'HD166'; 'Gl 699' / 'GJ 699' -> 'GJ699'; '* alf Cen C' -> 'ALFCENC'."""
    s = re.sub(r"^\*+\s*|^NAME\s+", "", ident.strip().upper())
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"^GL(?=\d)", "GJ", s)
    return s


def vizier_rows(source: str) -> list[dict]:
    text = get(f"{VIZIER}?-source={urllib.parse.quote(source)}&-out.max=unlimited&-out.all")
    rows, header = [], None
    for line in text.splitlines():
        if not line or line.startswith("#"):
            header = None if line.startswith("#Table") else header
            continue
        parts = line.split("\t")
        if header is None:
            header = [p.strip() for p in parts]
            continue
        if set(line.strip()) <= set("- \t") or parts[0].strip() in ("", "deg", "JD") and not parts[0].strip().isdigit():
            continue
        rows.append({h: p.strip() for h, p in zip(header, parts)})
    return rows


def hms(ra: str, de: str) -> tuple[float, float]:
    h, m, s = (float(x) for x in ra.split())
    sign = -1 if de.strip().startswith("-") else 1
    d, dm, ds = (abs(float(x)) for x in de.split())
    return 15 * (h + m / 60 + s / 3600), sign * (d + dm / 60 + ds / 3600)


def sep_arcsec(a: tuple[float, float], b: tuple[float, float]) -> float:
    ra1, d1, ra2, d2 = map(math.radians, (*a, *b))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 3600


def simbad_info(stars: list[dict]) -> dict[str, dict]:
    """source_id -> {pos2000, pm, ids:set} from SIMBAD, looked up by the star's SIMBAD, GJ or HIP name."""
    # every name the star has, in the forms SIMBAD stores them ("GJ 699", "HIP 87937", "* alf Cen C", "NAME ...")
    names: list[tuple[str, str]] = []
    for s in stars:
        for key in ("gliese", "hip", "simbad", "common_name"):
            v = (s.get(key) or "").strip()
            if not v:
                continue
            if key == "hip":
                names.append((s["source_id"], "HIP " + v if v.isdigit() else v))
            elif key == "gliese":
                names.append((s["source_id"], v))
                names.append((s["source_id"], re.sub(r"^GJ ", "Gl ", v)))
            else:
                names += [(s["source_id"], v), (s["source_id"], "* " + v), (s["source_id"], "NAME " + v),
                          (s["source_id"], "V* " + v)]
    out: dict[str, dict] = {}
    for i in range(0, len(names), 60):
        chunk = names[i:i + 60]
        lst = ",".join("'" + n.replace("'", "''") + "'" for _, n in chunk)
        rows = tap(SIMBAD, "SELECT j.id AS asked, b.oid, b.ra, b.dec, b.pmra, b.pmdec, i.id FROM ident j "
                           "JOIN basic b ON b.oid=j.oidref JOIN ident i ON i.oidref=b.oid "
                           f"WHERE j.id IN ({lst})")
        by_name = {}
        for r in rows:
            e = by_name.setdefault(r["asked"], {"pos2000": (float(r["ra"]), float(r["dec"])),
                                                "pm": (float(r["pmra"] or 0), float(r["pmdec"] or 0)), "ids": set()})
            e["ids"].add(norm(r["id"]))
        for sid, n in chunk:
            if n in by_name:
                out.setdefault(sid, by_name[n])
        print(f"  SIMBAD {min(i + 60, len(names))}/{len(names)}", file=sys.stderr)
    return out


def match(info: dict | None, cat: list[tuple[set, tuple[float, float] | None, str]]) -> str:
    if not info:
        return ""
    for ids, pos, label in cat:
        if ids & info["ids"]:
            return label
    for ids, pos, label in cat:
        if pos and sep_arcsec(pos, info["pos2000"]) <= POS_MATCH_ARCSEC:
            return label + " (position)"
    return ""


def koa_count(info: dict) -> tuple[int, str] | None:
    ra, dec = info["pos2000"]
    pmra, pmdec = info["pm"]
    yr = 10.0    # mid-window epoch 2010
    dec10 = dec + pmdec * yr / 3.6e6
    ra10 = ra + pmra * yr / 3.6e6 / max(math.cos(math.radians(dec)), 1e-6)
    try:
        rows = tap(KOA, "SELECT koaid, targname, koaimtyp FROM koa_hires WHERE "
                        f"CONTAINS(POINT('ICRS',ra,dec),CIRCLE('ICRS',{ra10:.6f},{dec10:.6f},{KOA_RADIUS_DEG:.6f}))=1")
    except Exception as e:   # noqa: BLE001
        print(f"  KOA failed: {e}", file=sys.stderr)
        return None
    lo, hi = (d.replace("-", "") for d in TELLIS_WINDOW)
    n, names = 0, set()
    for r in rows:
        day = r["koaid"][3:11]     # HI.YYYYMMDD.sssss.fits
        if r.get("koaimtyp") == "object" and lo <= day <= hi:
            n += 1
            names.add(r.get("targname", "").strip())
    return n, ";".join(sorted(x for x in names if x))[:120]


def main() -> None:
    stars = list(csv.DictReader(TARGETS.open(encoding="utf-8")))
    print("SIMBAD identifiers ...", file=sys.stderr)
    info = simbad_info(stars)
    print("Nidever et al. 2002 ...", file=sys.stderr)
    nid = []
    for r in vizier_rows("J/ApJS/141/503"):
        if not r.get("Name"):
            continue
        ids = {norm(r["Name"])} | ({norm(r["AName"])} if r.get("AName") else set())
        pos = (float(r["_RA"]), float(r["_DE"])) if r.get("_RA") else None
        nid.append((ids, pos, r["Name"]))
    print("Trifonov et al. 2020 ...", file=sys.stderr)
    tri = []
    for r in vizier_rows("J/A+A/636/A74/list"):
        if not r.get("Name") or not r.get("RAJ2000"):
            continue
        ids = {norm(r["Name"])} | ({norm(r["SimbadName"])} if r.get("SimbadName") else set())
        tri.append((ids, hms(r["RAJ2000"], r["DEJ2000"]), r["Name"]))
    print(f"  {len({x[2] for x in nid})} Nidever stars, {len(tri)} Trifonov stars", file=sys.stderr)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    cols = ["source_id", "name", "simbad_found",
            "reines2002optical", "reines2002_basis", "fields2025star", "fields2025_basis",
            "tellis2017search", "tellis2017_hires_exposures", "tellis2017_basis"]
    out = []
    for k, s in enumerate(stars):
        i = info.get(s["source_id"])
        n = match(i, nid)
        t = match(i, tri)
        kc = koa_count(i) if i else None
        if kc is None:
            tel, texp, tb = "unknown", "", "Keck Observatory Archive not reached" if i else "star not found in SIMBAD"
        else:
            tel = "probably searched" if kc[0] else "not searched"
            texp = str(kc[0])
            tb = (f"KOA HIRES object exposures within 40 arcsec, {TELLIS_WINDOW[0]} to {TELLIS_WINDOW[1]}"
                  + (f"; target names {kc[1]}" if kc[1] else ""))
        out.append({
            "source_id": s["source_id"], "name": s.get("common_name") or s.get("simbad") or "",
            "simbad_found": "yes" if i else "no",
            "reines2002optical": ("possibly searched" if n else "not searched") if i else "unknown",
            "reines2002_basis": (f"in Nidever et al. 2002 as {n}" if n else "not in Nidever et al. 2002") if i else "",
            "fields2025star": ("searched" if t else "not searched") if i else "unknown",
            "fields2025_basis": (f"in Trifonov et al. 2020 HARPS list as {t}" if t else "not in Trifonov et al. 2020") if i else "",
            "tellis2017search": tel, "tellis2017_hires_exposures": texp, "tellis2017_basis": tb})
        if k % 25 == 0:
            print(f"  KOA {k}/{len(stars)}", file=sys.stderr)
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    summary = {c: {} for c in ("reines2002optical", "fields2025star", "tellis2017search")}
    for r in out:
        for c in summary:
            summary[c][r[c]] = summary[c].get(r[c], 0) + 1
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
