# Nearby stars in the Price radio observing tables

Use [the radio ledger](../seed/ledgers/radio_coverage.csv) to locate observing dates worth checking for a star. It links the [359 nearby-star records](../seed/targets/nearest_stars.csv) to observation tables supplied by the Breakthrough Listen team. A row gives a lead for a coverage investigation. To quote a power limit, verify the target identity, usable frequencies, sensitivity, drift search and beam response from the underlying observations.

For example, the [Parkes listing on page 50](https://seti.berkeley.edu/listen2019/listen2019_tables.pdf#page=50) has Proxima Centauri under `ProxCen` at MJD 57790.719259. That is data row 134 of the third table. For Barnard’s Star, start with `GJ699` on [page 2](https://seti.berkeley.edu/listen2019/listen2019_tables.pdf#page=2) and [page 27](https://seti.berkeley.edu/listen2019/listen2019_tables.pdf#page=27). The two rows use different receivers.

## Source and version

The catalogue ID is `price2020breakthrough`. See [Price et al. (2020), AJ 159, 86](https://doi.org/10.3847/1538-3881/ab65f1), the [Breakthrough Listen release](https://seti.berkeley.edu/listen2019/) and the [authors’ 68-page observation supplement dated 17 June 2019](https://seti.berkeley.edu/listen2019/listen2019_tables.pdf). This ledger uses the supplement as published. It includes identifiers, dates and source locators for the matched subset. The PDF and full tables remain with the publisher and research team.

| Supplement table | Receiver | PDF pages | Printed data rows | Cadences in article Table 3 |
|---|---|---:|---:|---:|
| 1 | GBT L | 1–23 | 1,014 | 1,013 |
| 2 | GBT S | 24–47 | 1,071 | 1,076 |
| 3 | Parkes 10 cm | 48–68 | 948 | 966 |

The counts differ. The ledger preserves every matching printed row and makes no correction to force agreement. A printed row need not represent an independent cadence, a usable scan, a completed analysis or even a distinct star. A single row may be relevant to multiple components of a nearby system. Count unique `(paper, table, row)` keys to count source rows.

## Reading a match

A star can have several kinds of link. The last column counts each star once, using the first applicable status in this table. The ledger also retains its less certain leads.

| Status | Interpretation | Stars |
|---|---|---:|
| `exact_id` | One local identifier or normalized name matches the printed target. The printed position falls within the review threshold. | 102 |
| `system_only` | A shared identifier or system designation leaves component attribution uncertain. | 50 |
| `check_position` | A nearby position suggests a possible association, or an identifier has a large coordinate discrepancy. Verify before using it. | 33 |
| `no_match` | This lookup found no link under the rules below. The source may still have been observed under another name, in another beam or by another survey. | 174 |

These are **identifier and position checks**. They do not estimate the fraction of stars surveyed. In particular, GJ 65 A is explicitly listed. GJ 65 B has no matching label in this lookup. Its possible presence in the same beam needs a separate analysis.

## Method

1. Read each table in page order, counting only its dated data lines. Preserve repeated target visits, printed dates, instrument labels and note numbers.
2. Compare HIP and Gliese identifiers, SIMBAD names and common names already in the nearby-star sample. Ignore case and spacing, expand `ProxCen` to `Proxima Cen`, allow the optional J in numeric 2MASS designations and remove leading zeroes from an LP number after its hyphen. No live catalogue resolution is required.
3. Keep shared identifiers, HIP entries for known multiples and unsuffixed Gliese system references for multiples at system level. Composite labels such as GJ 473 AB can point to A and B collectively. An explicit different Gliese component cannot qualify through proximity alone.
4. Compute the great-circle separation between the **printed coordinates** and the local sample coordinates. There is no proper-motion, parallax or epoch correction in this lookup. An otherwise exact link over 120 arcsec is marked for review. A position within 45 arcsec can suggest a lead in the absence of a matching identifier. Both thresholds are editorial triage choices. They have no connection to telescope beam sizes. High proper motion, coordinate rounding and missing aliases can produce missed or misleading matches.
5. For each proposed association, propagate the source to the observing epoch, check the pointing and neighbouring sources, then inspect the usable part of the band. The [public archive](https://seti.berkeley.edu/listen2019/opendata.html) can help locate data products. Flag unavailable information explicitly.

## CSV fields

| Header | Meaning |
|---|---|
| `source_id`, `name` | Gaia identifier and common name in the local sample. Read identifiers as text to preserve every digit. |
| `paper`, `status`, `basis` | Paper ID, classification and the local field used, or `position` for a proximity lead. |
| `target`, `table`, `row`, `page` | Printed target label, numbered table, one-based data row within that table and one-based PDF page. Row numbers are derived locators. |
| `mjd`, `receiver` | Modified Julian Date exactly as printed, and receiver from the table heading. |
| `notes` | Original note numbers, comma-separated if necessary. Codes 1 and 2 concern the diagnostic pulsar. Code 3 flags missing power below 1,230 MHz. Code 4 concerns 2-bit input. See the footnotes on pages 23, 47 and 68. |
| `separation_arcsec` | Uncorrected angular separation in arcseconds, rounded to one decimal place. |

For `no_match`, all fields after `status` are empty. A blank `notes` field means no printed note code was found for that row.

## Rebuilding

Run the builder from the repository root with Python 3.11 or later and `pdftotext` on the executable path. It downloads the pinned PDF into memory. Server startup and ordinary tests use the local CSV without network access.

```sh
python scripts/build_radio_ledger.py --check
python scripts/build_radio_ledger.py --pdf /path/to/listen2019_tables.pdf --check
python -m pytest -q tests/test_radio_ledger.py
```

Omit `--check` to regenerate the CSV. The builder rejects a changed PDF or a change in extracted row counts so that a different source version can be reviewed before use.

The source SHA-256 is `a752e07316b3b54a2aafd26f4a6b09407bb30760b15d7096229ff5f987358cc3`.
