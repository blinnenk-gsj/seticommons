"""Offline checks for the nearby-star links into Price et al.'s printed observing tables."""
from __future__ import annotations

import csv
from collections import Counter, defaultdict

import pytest

from scripts import build_radio_ledger as radio


def test_read_tables_preserves_repeats_page_breaks_and_notes():
    source = """Table 1. Observation listing, L-band
    Target Date RA DEC Spectral type Distance Notes
    GJ699 57457.555556 17:57:48 04:41:36 M4 1.8   4
    \fTable 1. Observation listing, L-band
    GJ699 57458.555556 17:57:48 04:41:36 M4 1.8   1,4
    4
      A footnote
    \fTable 2. Observation listing, S-band
    GJ699 57689.903762 17:57:48 04:41:36 M4 1.8
    \f"""
    rows = radio.read_tables(source)
    assert [(e.table, e.row, e.page, e.notes) for e in rows] == [
        (1, 1, 1, "4"), (1, 2, 2, "1,4"), (2, 1, 3, "")]
    assert rows[0].mjd == "57457.555556"
    with pytest.raises(ValueError, match="Unparsed observation"):
        radio.read_tables(source.replace("57457.555556", "57457.5"))
    with pytest.raises(ValueError, match="Supplement changed"):
        radio.extract(b"different edition")


def test_aliases_positions_and_shared_systems_are_distinct():
    assert radio.normalize("GJ 83.1") != radio.normalize("GJ831")
    assert radio.normalize("LP 944-20") == radio.normalize("LP944-020")
    assert radio.normalize("2MASS J08173001-6155158") == radio.normalize("2MASS08173001-6155158")
    assert radio.normalize("ProxCen") == radio.normalize("Proxima Cen")
    assert radio.classify("HIP123", {"HIP123": "hip"}, True, False, 0)[0] == "system_only"
    assert radio.classify("HIP123", {"HIP123": "hip"}, False, False, 121)[0] == "check_position"
    assert radio.classify("GJ65A", {"GJ65B": "gliese"}, False, True, 1) is None
    assert radio.classify("GJ1245AC", {"GJ1245B": "gliese"}, False, True, 1) is None
    assert radio.classify("GJ1245AC", {"GJ1245C": "gliese"}, False, True, 1)[0] == "system_only"
    assert radio.classify("HIP1", {}, False, False, 0) == ("check_position", "position")
    assert radio.classify("HIP1", {}, False, False, 46) is None
    # RA wraparound, hours to degrees and the sign of a negative zero declination.
    a = radio.position("23:59:59", "-00:00:10")
    b = radio.position("00:00:01", "00:00:30")
    assert radio.separation(a, b) == pytest.approx(50, abs=.001)


def test_published_radio_ledger_preserves_provenance_and_unknowns():
    with radio.TARGETS.open(encoding="utf-8", newline="") as f:
        stars = {s["source_id"]: s["common_name"] for s in csv.DictReader(f)}
    by_star = defaultdict(list)
    printed = {}
    with radio.OUT.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames) == radio.FIELDS
        for row in reader:
            sid = row["source_id"]
            assert row["name"] == stars[sid] and row["paper"] == radio.PAPER
            by_star[sid].append(row)
            if row["status"] == "no_match":
                assert not any(row[k] for k in radio.FIELDS[4:])
                continue
            assert row["status"] in ("exact_id", "system_only", "check_position")
            assert row["basis"] and row["target"]
            table = int(row["table"])
            assert row["receiver"] == radio.RECEIVERS[table]
            assert 1 <= int(row["row"]) <= radio.TABLE_ROWS[table]
            lo, hi = {1: (1, 23), 2: (24, 47), 3: (48, 68)}[table]
            assert lo <= int(row["page"]) <= hi
            assert len(row["mjd"].split(".")[1]) == 6
            assert float(row["separation_arcsec"]) >= 0
            # Different nearby components can legitimately refer to the same printed row.
            facts = tuple(row[k] for k in ("page", "target", "mjd", "receiver", "notes"))
            assert printed.setdefault((table, row["row"]), facts) == facts
    assert by_star.keys() == stars.keys()
    priority = ("exact_id", "system_only", "check_position", "no_match")
    strongest = Counter()
    for rows in by_star.values():
        assert len({(r["table"], r["row"]) for r in rows}) == len(rows)
        statuses = {r["status"] for r in rows}
        assert "no_match" not in statuses or len(rows) == 1
        strongest[min(statuses, key=priority.index)] += 1
    assert [strongest[k] for k in priority] == [102, 50, 33, 174]
    assert len(printed) == 854
    assert printed[3, "134"] == ("50", "ProxCen", "57790.719259", "Parkes 10 cm", "")
    assert printed[1, "70"] == ("2", "GJ699", "57457.555556", "GBT L", "4")
    assert {r["status"] for r in by_star["5140693571158946048"]} == {"no_match"}
    assert {r["status"] for r in by_star["2947050466531873024"]} == {"system_only", "check_position"}
