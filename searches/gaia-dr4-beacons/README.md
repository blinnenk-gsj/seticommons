# Flashes and pulsing beacons among Gaia DR4 short-timescale variables (`gaia-dr4-beacons`)

SETI Commons core search `core-gaia-dr4-short-timescale-beacon-prefilter`: "Search for flashes and pulsing beacons
among 8.4 million fast-varying Gaia stars".

A pre-registered, distributed search of Gaia DR4 per-CCD G photometry for stars that brighten for a few seconds
(a run of 2-3 consecutive AF CCDs, about 5-15 s), more than once, or in a train of pulses locked to a period. The
sample is the stars of `gaiadr4.vari_short_timescale`, the DR4 table of sources whose per-CCD photometry varies on
timescales down to tens of seconds. Every one of its 8,386,659 rows also gets a fixed catalogue score, so the
search publishes a ranked list for later per-CCD follow-up of the faint ones. The exact test, thresholds and
decision rules are in [preregistration.md](preregistration.md). Nothing this search finds is called artificial:
each event ends as an artefact, a known astrophysical event, or "unexplained after checks".

**Status:** draft plan, built and checked locally on 2026-12-09 on two shards (one in each of two sky regions).
Not launched. `code_url` in `plan.json` is the placeholder `https://github.com/OWNER/gaia-dr4-beacons` and `commit`
is a fixed placeholder; launch uses the platform-hosted pipeline route (`openseti:pipeline`, pinned with
`opensetikit.pin`), and the plan is rebuilt then.

## What changed from the core-search text, and why

- **No DataLink.** The core text planned to rank all 8.4 million rows and then request per-CCD photometry for the top
  2,000 and a random 2,000 through DataLink (about 50 sources per call; HTTP 503 on 2026-12-06/07). DR4 also ships
  the per-CCD photometry of every G < 16 source in bulk (the "Golden sample", 5225 files, 1.303 TB). This search
  reads those files directly, so it tests **every** short-timescale source with G < 16 (about 500 per shard, about
  2.7 million in all, 1.4 million after the sample cuts), not a top 2,000, and the control set is 10% of all other
  stars in the same file (about 1,750-2,150 per shard) instead of a random 2,000.
- **Shard = one Golden-sample file**, not a HEALPix level-3 pixel of the short-timescale table. The short-timescale
  rows are split among the files by source_id interval, so the intervals tile the whole table exactly once and the
  faint rows (G > 16, about 59% on the test shard) still get the catalogue score.
- **The flash test is calibrated by its own mirror** (the same test on dimming events), because development showed
  that 2-3-CCD events of both signs are common in the per-CCD data (see below).
- **Brighter neighbours within 10 arcsec** are a vetting check, not a cut: the TAP cross-match for them was aborted
  by the archive (too slow for one job per shard).

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV and shard answer out (`--save-input` / `--input` for offline reruns, `--calibration` for the calibration phase) |
| `dr4data.py` | DR4 data access: shard key to bulk file, parallel HTTP range reads of Parquet columns, list columns to arrays, async TAP |
| `calibrate.py` | applies the pre-registered threshold rule to the calibration shards' outputs |
| `completeness.py` | injection-recovery of flashes, repeated flashes and pulse trains in real per-CCD light curves; rate limits |
| `measure.py` | runs a script and reports wall time, CPU time and peak RAM (used for the numbers below) |
| `make_shards.py` | builds the shard list from the CDN file list and writes it into `plan.json` and `plan_calibration.json` |
| `make_fixture.py` | writes the offline test fixture from saved inputs |
| `preregistration.md` | hypothesis, sample, exact test, thresholds, calibration rule, decision rules, outcomes |
| `plan.json` | config for the kit's plan builder: 5225 shards (spec: next file of the region, file size; size_mb), test shard `cc-0102-001-003` |
| `plan_calibration.json` | the calibration phase: 200 shards (every 26th), `--calibration`, test shard `cc-000-001-001` |
| `calibration_shards.json` | the 200 calibration shard keys |
| `shards.json` | key to spec, written by `plan build` (`next` closes each shard's short-timescale interval) |
| `shard_list.json` | the same list with sizes, from `make_shards.py` |
| `plan_answer.json`, `plan_answer_calibration.json` | built plan answers (kit output, compact JSON) |
| `results/` | completeness and calibration output for the development shards |
| `tests/` | offline tests with a 233 kB fixture of real DR4 rows (55 sources of the test shard) |
| `opensetikit/` | unmodified copy of the SETI Commons search kit 0.2.0 (`openseti/static/kit/opensetikit`) |
| `SEED_FRAGMENT.yaml` | ready-to-paste pipeline, focus and campaign entries for the seed files |
| `LICENSE` | Apache-2.0 (code); Gaia rows in fixtures are CC BY-NC 3.0 IGO |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, pyarrow; pytest for the tests). Run from this folder.

```
python search.py --shard cc-0102-001-003                         # live: CDN bulk file + Gaia TAP
python search.py --shard cc-0102-001-003 --save-input cache      # also keep the inputs (72 MB npz)
python search.py --shard cc-0102-001-003 --input cache           # offline rerun, same digest
python completeness.py --shard cc-0102-001-003 --input cache -o results
python calibrate.py out/ -o results/calibration.json             # on the calibration shards' CSVs
python -m pytest tests -q
python make_shards.py                                            # shard lists into plan.json / plan_calibration.json
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

Build `plan_calibration.json` first (in this folder its build writes a 200-entry `shards.json`), then `plan.json`
(which rewrites the full 5225-entry `shards.json`).

## Data access (checked 2026-12-09)

- `epoch_photometry_ccd` (23 TB, 29 TB in the README of the bulk repository) is not in TAP; in full it is DataLink
  or Helpdesk SFTP only. Its G < 16 part is bulk: `Gaia/gdr4/Golden_sample/EpochPhotometryCcdGoldenSample/`,
  5225 files (`_data_file_sizes.txt`), 1.303 TB, mean 249 MB. The files use the same 1788 HEALPix regions (levels
  2-6) as the short-timescale bulk files; inside a region they hold contiguous source_id ranges.
- One row per field-of-view transit: `sm_flux`, `af_flux` (AF1..AF9), `af_obs_time`, per-CCD flag arrays
  (`ccd_acq_flags` 10, `ccd_proc_flags` 20, `phot_ccd_proc_flags` 12) and transit flags. Each file has 3 row groups,
  so reads are whole column chunks. The pipeline reads 10 of 19 columns. It skips `af_obs_time` (the largest) and
  times each CCD as `sm_obs_time` + 9.915 + 4.86 (k-1) s (preceding field of view) or + 5.06 + 4.86 (k-1) s
  (following), measured on the test shard: 98% of transits within 0.01 s, 1% up to 2 s late.
- `gaiadr4.vari_short_timescale` and its joins come from one asynchronous TAP job per shard (10-26 s). A per-source
  cone cross-match for brighter neighbours was aborted by the archive and is not used.

## Measured per shard

| | `cc-0102-001-003` (test shard) | `cc-000-001-001` (calibration test shard) |
|---|---|---|
| sky (median of short-timescale rows) | region 0102 (HEALPix level 3); RA 61.9, Dec +33.1, b = -13.7 | region 000 (level 2, pixel 0); RA 45.3, Dec +5.0, b = -44.9 |
| file | 259.8 MB, 1 356 183 transit rows, 18 025 sources | 309.0 MB, 1 587 344 transit rows |
| downloaded | **72.0 MB** in 14 range requests (27.7% of the file) + one TAP job | **85.7 MB** in 17 requests + footer of the next file + TAP |
| wall time, live | 100-141 s (CDN 48 s at about 1.5 MB/s, TAP 26 s, scoring about 26 s) | 116 s (CDN 43 s, TAP 10 s; with `--save-input`) |
| CPU time | 24-26 s | 28 s (offline) |
| peak RAM | 1.65 GB offline, about 2.5 GB live | 1.93 GB offline, 2.60 GB live with `--save-input` |
| short-timescale rows in interval | 1272; 518 with per-CCD data and >= 20 usable transits; 260 in the sample | 1184; 499 scored; 283 in the sample |
| controls scored | 1757 | 2147 |
| candidates | 1 (a single flash, see below) | 0 |
| digest | `f612fe2d804d6e95dcb08465d7df3fda20ae401c6a3b8b84d3e7530ace4f0af2` (live in `plan build` and offline: identical) | `1b15e9d1a51060905a32c0b5c65ea94a920d9d1bb45416fe0c4c3f86baa6a9ab` (live and offline: identical) |

`plan.json` sets `ram_gb: 3` and `download_gb: 0.09` (each shard also carries its own `size_mb`, 27.7% of its file).

## What the development shards showed

- **2-3-CCD events are common and come in both signs.** Per-CCD values have heavy tails: 1% of usable values are
  more than 4 sigma from the transit's trend line in either direction (Gaussian: 6e-5), more at AF1 and AF9. On the
  test shard 12 sample stars have a clean flash with every CCD >= 15 sigma, and 14 have a clean dimming event of the
  same strength. A test that ignores the mirror would flag a few per cent of all stars.
- **They come in bursts during particular scans.** Before the same-scan test, about 90% of flash-class events have
  another source's flash-class event within 10 s; shifting the times by 15 s barely changes that, so the bursts last
  minutes. The +-60 s Poisson test removes about a third of events. A sharper common-mode test is an open issue.
- **Strong brightenings outnumber strong dimmings** (controls, strength >= 50: 12 against 3 on the test shard), the
  pattern expected from asteroids and from stars of Gaia's other field of view crossing the window. Many look like
  clean 10-80% brightenings in two CCDs of ordinary G = 14-16 stars. These are the main imitators; vetting checks
  `sso_observation` and the other field of view.
- **Short-timescale stars show more events of both signs than controls** (test shard, >= 15 sigma: 12 and 14 of 260
  sample stars against 42 and 23 of 1757 controls). The short-timescale selection itself was made from per-CCD
  scatter, so part of this is selection, not astrophysics.
- **Test-shard candidate:** Gaia DR4 170408569843874176 (G = 13.1, short-timescale class S, frequency 65.7 c/d). In
  one transit (TCB day 2112.340) AF8 and AF9 read 1.17 and 1.67 times the transit level, min strength 160 sigma;
  no processing flag on those CCDs, no excess of events in the scan. It sits at the end of the CCD row, so the
  event may have continued after the star left the field. Not vetted. Under the pre-registered calibration rule
  applied to this shard alone, Z_SINGLE would rise to 200 and this source would not be a candidate.

## Completeness and limits (results/completeness_cc-0102-001-003.md)

Injected into half of the scored sources of the test shard (seed 20261209), whole shard re-scored, Z_SINGLE = 100,
Z_REPEAT = 15, ZF_CUT = 6. Sample exposure: 200 star-hours of AF time (260 stars). "5 s" = one CCD, which is
never a flash by design (cosmic-ray-like), so those columns are near 0%.

| recovered (as candidate) | amplitude 0.05 | 0.1 | 0.2 | 0.5 | 1.0 |
|---|---|---|---|---|---|
| single flash, 10 s (z_flash >= 100) | 0% | 0% | 15% | 59% | 78% |
| single flash, 10 s, detected as clean flash >= 15 (counted, not vetted) | 29% | 69% | 78% | 79% | 79% |
| two flashes, 10 s (repeat) | 20% | 54% | 63% | 64% | 63% |
| pulse train at the catalogue frequency, 10 s pulses | 14% | 31% | 36% | 41% | 38% |

Recovery saturates near 80% (single) and 60-65% (repeat) because flagged CCDs, edge transits and the same-scan
test remove some injections. Rate limit from this one shard if nothing stays unexplained (95%): single 10-s
flashes of 50% amplitude, R < 0.03 per star per hour; 100%, R < 0.021. Over the full search (about 5,200 times the
exposure) these limits scale down by about the same factor, to about 6e-6 and 4e-6 per star per hour.

## Threshold calibration

On the test shard alone the pre-registered rule gives Z_REPEAT = 15, Z_SINGLE = 200 (one sample single flash >= 100
projects to 5225 > the 2000 budget), ZF_CUT = 6 (`results/calibration_cc-0102-001-003.json`). On both development
shards together it gives Z_REPEAT = 20 (two mirror repeats in `cc-000-001-001`), Z_SINGLE = 200, ZF_CUT = 6
(`results/calibration_2shards.json`). With 200 calibration shards one event projects to 26 in the whole search, so
the "<= 10" conditions in practice require zero mirror events at the chosen level.

## Whole-search estimate

5225 shards; 0.361 TB downloaded in total (27.7% of each file, as measured; each shard computed once), plus 200
calibration shards (about 14 GB) re-run in the sweep with the final thresholds. About 1.4 million sample stars and
about 2.7 million short-timescale stars with per-CCD data (projected from the two development shards), 8.4 million
catalogue scores.

Per shard on a home connection: about 2 min wall (half of it download), 25-30 s CPU, up to about 2.6 GB RAM, plus
one TAP job.

| agents (one shard at a time each) | wall time for the sweep | agent-hours | download per agent |
|---|---|---|---|
| 100 | about 1.8 h | about 175 | 3.6 GB |
| 500 | about 21 min | about 175 | 0.72 GB |
| 2,000 | about 5-10 min, if the archive keeps up | about 175 | 0.18 GB |

CPU in total: about 40 CPU-hours. The limit at scale is the archive, not the volunteers: 5225 asynchronous TAP jobs
(ESA's TAP refused jobs when its synchronous queue was full during the grey-dip work) and 0.36 TB from the CDN
in a short time. With 2,000 agents the sweep should be throttled (for example a few hundred concurrent shards).

## Known limitations and open issues

1. **Instrument events dominate.** The flash and mirror counts are nearly equal below about 30 sigma; above it,
   brightenings outnumber dimmings, which points to moving and superposed sources. Only repeats, pulse trains and
   very strong single flashes become candidates; weaker single flashes are counted, not vetted.
2. **Same-scan test is weak.** It removes about a third of events; bursts last minutes. Issue `f2-bi-same-scan-test`.
3. **Asteroids and the other field of view are not modelled in the pipeline**, only at vetting
   (`f2-bi-sso`, `f2-bi-other-field`).
4. **CCD times are approximate** (fixed offsets; 1% of transits up to 2 s off). They matter only for the pulse-train
   fold at the highest catalogue frequencies (72 c/d = 20 min: 2 s is 0.0017 in phase, below the 0.02 window).
5. **Faint sources have no per-CCD data.** About 59% of short-timescale rows (G > 16) get only the catalogue score.
6. **Durations covered:** flashes of about 5-15 s inside the 44-s AF crossing. Single-CCD events (< 5 s) are
   counted but never candidates (cosmic rays); events of 4 or more CCDs count as "broad". Pulses with periods
   shorter than about 45 s (several pulses in one transit) are not tested.
7. **Pulse-train test uses the catalogue frequency only** (x 0.5, 1, 2); a beacon with another period is found only
   as a repeating flash.
8. **Two development shards, not blind.** The thresholds and tests were designed on the test shard; the calibration
   phase fixes them before any other shard is looked at.
9. **Exclusions follow the core text** (eclipsing binaries, RR Lyrae, delta Scuti, flaring stars excluded from the
   candidate sample; they are still scored and counted).
10. **Integrity.** Partial range reads cannot be checked against `_MD5SUM.txt`; Parquet decoding fails on a corrupted
    read, but a silent bit flip in a value would not be caught.
11. **Placeholders.** `code_url` and `commit` are placeholders; the TAP rows depend on ESA serving the same DR4 tables.
12. **Fixture licence.** The pytest fixture holds real Gaia DR4 rows (233 kB), CC BY-NC 3.0 IGO.

## Licence and credit

Code: Apache-2.0 (`LICENSE`). Gaia DR4 data: CC BY-NC 3.0 IGO (https://www.cosmos.esa.int/web/gaia-users/license);
cite the Gaia Collaboration DR4 papers (https://www.cosmos.esa.int/web/gaia-users/credits).
