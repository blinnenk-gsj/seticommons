"""Build nearby-star links to the printed Price et al. observation tables. See docs/RADIO_LEDGER.md."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import math
import re
import subprocess
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / "seed" / "targets" / "nearest_stars.csv"
OUT = ROOT / "seed" / "ledgers" / "radio_coverage.csv"
PAPER = "price2020breakthrough"
SUPPLEMENT = "https://seti.berkeley.edu/listen2019/listen2019_tables.pdf"
SHA256 = "a752e07316b3b54a2aafd26f4a6b09407bb30760b15d7096229ff5f987358cc3"
RECEIVERS = {1: "GBT L", 2: "GBT S", 3: "Parkes 10 cm"}
TABLE_ROWS = {1: 1014, 2: 1071, 3: 948}
FIELDS = ("source_id", "name", "paper", "status", "basis", "target", "table", "row", "page", "mjd",
          "receiver", "notes", "separation_arcsec")
# These are manual-review thresholds on printed coordinates, never receiver beam widths.
NEARBY_ARCSEC = 45
REVIEW_ARCSEC = 120
GJ = re.compile(r"(GJ\d+(?:\.\d+)?)([ABCD]*)")
COORD = r"\d{2}:\d{2}:\d{2}(?:\.\d+)?"
ENTRY = re.compile(rf"\s*(\S+)\s+(5\d{{4}}\.\d{{6}})\s+({COORD})\s+([+-]?{COORD})(.*)")


@dataclass(frozen=True)
class Entry:
    table: int
    row: int
    page: int
    target: str
    mjd: str
    ra: str
    dec: str
    notes: str


def extract(pdf: bytes) -> str:
    if hashlib.sha256(pdf).hexdigest() != SHA256:
        raise ValueError("Supplement changed. Review its version and tables before rebuilding.")
    return subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf, stdout=subprocess.PIPE,
                          check=True, timeout=60).stdout.decode("utf-8")


def read_tables(text: str) -> list[Entry]:
    """Count data rows from one inside each table. Preserve repeats, exact dates and note codes."""
    rows = []
    counts = Counter()
    for page, block in enumerate(text.rstrip().split("\f"), 1):
        title = re.search(r"Table\s+([123])\.\s+Observation listing", block)
        if not title:
            raise ValueError(f"Missing receiver table header on page {page}")
        table = int(title[1])
        for line in block.splitlines():
            match = ENTRY.fullmatch(line)
            if not match:
                if re.search(r"\b5\d{4}\.\d+\b|\d+:\d+:\d+", line):
                    raise ValueError(f"Unparsed observation on page {page}: {line!r}")
                continue
            target, mjd, ra, dec, tail = match.groups()
            flag = re.search(r"\s([1-4](?:,\s*[1-4])*)\s*$", tail)
            notes = flag[1].replace(" ", "") if flag else ""
            counts[table] += 1
            rows.append(Entry(table, counts[table], page, target, mjd, ra, dec, notes))
    return rows


def position(ra: str, dec: str) -> tuple[float, float]:
    def degrees(value):
        d, m, s = map(float, value.lstrip("+-").split(":"))
        if m >= 60 or s >= 60:
            raise ValueError(f"Bad sexagesimal coordinate: {value}")
        return (-1 if value.startswith("-") else 1) * (d + m / 60 + s / 3600)

    return math.radians(15 * degrees(ra)), math.radians(degrees(dec))


def separation(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle separation in arcseconds for two positions supplied in radians."""
    ra, dec = a
    other_ra, other_dec = b
    h = (math.sin((dec - other_dec) / 2) ** 2
         + math.cos(dec) * math.cos(other_dec) * math.sin((ra - other_ra) / 2) ** 2)
    return math.degrees(2 * math.asin(math.sqrt(min(1, h)))) * 3600


def normalize(name: str) -> str:
    key = "".join(name.upper().split())
    if key == "PROXCEN":
        return "PROXIMACEN"
    key = re.sub(r"^2MASSJ(?=\d)", "2MASS", key)
    return re.sub(r"^(LP\d+-)0+(?=\d)", r"\1", key)


def aliases(star: dict) -> dict[str, str]:
    keys = {}
    for field in ("simbad", "common_name", "gliese", "hip"):
        if star[field]:
            label = ("HIP" if field == "hip" else "") + star[field]
            keys[normalize(label)] = field
    return keys


def classify(key, names, is_shared, multiple, offset):
    """An exact printed identifier still does not imply useful on-axis sensitivity."""
    gj = GJ.fullmatch(key)
    if key in names:
        basis = names[key]
        # Ambiguous HIP designations and unsuffixed GJ system labels do not identify a component.
        if is_shared or (multiple and (key.startswith("HIP") or (gj and not gj[2]))):
            return "system_only", basis
        if offset > REVIEW_ARCSEC:
            return "check_position", basis
        return "exact_id", basis
    if gj:
        for alias in names:
            component = GJ.fullmatch(alias)
            if component and component[1] == gj[1]:
                if not gj[2] or (len(gj[2]) > 1 and component[2] in gj[2]):
                    return "system_only", "gliese"
                # Explicitly different components in the same system.
                return None
    if offset <= NEARBY_ARCSEC:
        return "check_position", "position"
    return None


def crossmatch(stars: list[dict], entries: list[Entry]) -> list[dict]:
    ids = [s["source_id"] for s in stars]
    if not all(ids) or len(set(ids)) != len(ids):
        raise ValueError("Each nearby star needs a unique source_id")
    names = {s["source_id"]: aliases(s) for s in stars}
    used = Counter(k for keys in names.values() for k in keys)
    # Repeated dates or a change in printed coordinates never overwrite an earlier row.
    groups = defaultdict(list)
    for e in entries:
        groups[normalize(e.target), position(e.ra, e.dec)].append(e)
    output = []
    for star in stars:
        sid = star["source_id"]
        coords = tuple(math.radians(float(star[k])) for k in ("ra", "dec"))
        base = {"source_id": sid, "name": star["common_name"], "paper": PAPER}
        matches = []
        for (label, sky), rows in groups.items():
            offset = separation(coords, sky)
            match = classify(label, names[sid], used[label] > 1, star["multiplicity"] != "1", offset)
            if match is None:
                continue
            status, basis = match
            for row in rows:
                matches.append(dict(base, status=status, basis=basis, target=row.target, table=row.table,
                                    row=row.row, page=row.page, mjd=row.mjd, receiver=RECEIVERS[row.table],
                                    notes=row.notes, separation_arcsec=f"{offset:.1f}"))
        if matches:
            output.extend(sorted(matches, key=lambda r: (r["table"], r["row"])))
        else:
            output.append(dict(base, status="no_match"))
    return output


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", type=Path, help="Use a local copy of the pinned supplement")
    ap.add_argument("--check", action="store_true", help="Compare with the committed ledger without writing")
    args = ap.parse_args()
    if args.pdf:
        pdf = args.pdf.read_bytes()
    else:
        with urllib.request.urlopen(SUPPLEMENT, timeout=45) as response:
            pdf = response.read(2_000_000)
    entries = read_tables(extract(pdf))
    counts = Counter(e.table for e in entries)
    if counts != TABLE_ROWS:
        raise ValueError(f"Unexpected extracted row counts: {counts}")
    with TARGETS.open(encoding="utf-8", newline="") as f:
        output = crossmatch(list(csv.DictReader(f)), entries)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(output)
    if args.check:
        if OUT.read_text(encoding="utf-8") != buf.getvalue():
            raise SystemExit("Radio ledger differs from the pinned source and nearby-star sample.")
    else:
        OUT.write_text(buf.getvalue(), encoding="utf-8", newline="\n")
    print(f"{len(entries)} source rows, {len(output)} ledger rows")
    for status in ("exact_id", "system_only", "check_position", "no_match"):
        print(f"{status}: {len({r['source_id'] for r in output if r['status'] == status})} stars")


if __name__ == "__main__":
    main()
