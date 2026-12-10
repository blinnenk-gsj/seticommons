# Flashes and timed signals in the ZTF public alert stream (SETI Commons core search `core-rubin-live-broker-filter`, archival version)

A pre-registered, distributed replay of the public ZTF alert archive, one night per shard, through the three rules
planned for a live Rubin broker filter:

- **A, SETI-Ellipsoid alerts:** a good alert on a Gaia DR4 star while it sits inside its SETI-Ellipsoid crossing
  window for one of six anchor events (SN 1987A, SN 2011fe, SN 2014J, GW170817, GRB 221009A, SN 2023ixf);
- **B, periodic top-hat brightenings:** a strictly periodic, flat-topped brightening in one band's 30-day forced
  photometry that beats constant, sinusoid, two-harmonic and RR Lyrae-like models by Delta BIC > 30;
- **C, single-band flashes:** a source detected at least three times on two or more nights in one band while the
  other band, measured within three days, stays at zero and at least ten times fainter (a narrow line or laser
  inside one filter would do this).

The exact test, thresholds and decision rules are in [preregistration.md](preregistration.md). Nothing this search
finds is called artificial: each flag ends as an artefact, a known astrophysical source, or "unexplained after
checks".

**Why a replay and not the live filter.** A live stream has no fixed shards, Rubin's alert archive is open only to
data-rights holders, and live broker access needs accounts a human must create. [FEASIBILITY.md](FEASIBILITY.md)
explains this and the path from this replay to the live Rubin filter, which reuses the same rule functions.

Status: draft plan, built and checked locally on 2026-12-09/10. `code_url` in `plan.json` is the placeholder
`https://github.com/OWNER/alert-stream-flashes` and `commit` a fixed placeholder; at launch the pipeline goes on the
platform-hosted route (`code_url` `openseti:pipeline`, commit = the pinned pipeline id), and the plan is rebuilt.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one night in, canonical CSV and shard answer out; footprint, rules A, B and C |
| `alertdata.py` | ZTF public alert archive: night keys, streaming or parallel-range download, Avro parsing, compact records, `--save-input` files |
| `ellipsoid.py` | SETI-Ellipsoid crossing times, anchor list, and the builder of the frozen star list (Gaia DR4 TAP) |
| `ellipsoid_stars.csv.gz` | frozen star list v0: star-anchor windows (must be pinned with the pipeline) |
| `calibrate.py` | rule B false-flag rate on scrambled light curves; rule C flag counts at the two ratio cuts |
| `completeness.py` | injection-recovery for rules B and C in real forced photometry; rule A depth from the night's limits |
| `preregistration.md` | hypothesis, sample, exact tests, thresholds, calibration rule, decision rules, outcomes |
| `plan.json`, `PLAN_NOTES.md` | config for the kit's plan builder (905 shards, test shard `ztfa-20260827`) and the extra body text. `run_command` re-runs the test shard from `live_cache/` (the live run gave the same digest), so building the plan does not download the night again |
| `shard_sizes.json` | download size of every non-empty night (MB, from the archive index of 2026-12-09) |
| `shards.json`, `plan_answer.json` | written by `plan build` |
| `SEED_FRAGMENT.yaml` | ready-to-paste pipeline, focus and campaign entries |
| `FEASIBILITY.md` | what blocks the live filter, and the path to it |
| `opensetikit/` | unmodified copy of the SETI Commons search kit 0.2.0 |
| `tests/` | offline tests: synthetic checks of each rule and a 0.68 MB fixture of 950 real alerts of the test night |
| `results/` | calibration and completeness output for the test night |
| `live_cache/`, `out_live/` | the live run's saved compact alerts and outputs (`results_live_run.log`: wall time and peak RAM) |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, fastavro; pytest for the tests). Run from this
folder.

```
python search.py --shard ztfa-20260827                          # live: stream the night (no disk use)
python search.py --shard ztfa-20260827 --parallel 8             # live: 8 range requests to a temporary file
python search.py --shard ztfa-20260827 --save-input cache       # also keep the compact alerts (5.3 MB here)
python search.py --shard ztfa-20260827 --input cache            # offline rerun, same digest
python calibrate.py --shard ztfa-20260827 --input cache -k 200 -o results/calibration_ztfa-20260827.json
python completeness.py --shard ztfa-20260827 --input cache -n 200 -o results
python ellipsoid.py build                                       # rebuild the star list (Gaia DR4 TAP)
python alertdata.py nights                                      # list nights and sizes from the archive index
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

## Design

- **Shard = one UTC night** (`ztfa-YYYYMMDD`), the file `ztf_public_YYYYMMDD.tar.gz` of https://ztf.uw.edu/alerts/public/.
  The archive index of 2026-12-09 lists 2330 non-empty nights since 2018-06-01 (20.5 TB). Forced photometry
  (`fp_hists`, schema 4.02) starts on the night of 2023-10-17 (found by reading the first alerts of nights around
  that date). The plan's sweep is the **905 non-empty nights from 2023-10-17 to 2026-12-08: 8.40 TB, median night
  9.1 GB, 5-95% range 1.3-17 GB, largest 39 GB.** A second pass over the 1424 earlier nights (12.1 TB) could run
  rule A only; it is not in the plan.
- **Download.** A gzip stream cannot be read from the middle, so each shard downloads its whole night. By default
  it is streamed and parsed on the fly, never written to disk; `--parallel N` downloads it first with N range
  requests (needs the disk for the night, deleted afterwards). Each alert is cut at once to the fields the rules use
  (no cutouts, forced photometry from the alert's own quadrant only), so memory stays small. A restarted download
  re-reads the night from the start; alerts are kept by candid, so repeats count once. The archive publishes no
  checksums.
- **Footprint.** The pipeline rebuilds the night's sky coverage from the alerts: each ZTF quadrant (field, rcid)
  with at least 6 alerts spread over 500 pixels gets an affine pixel-to-sky map (RMS <= 3 arcsec). That gives the
  monitored area (for rule C limits) and decides whether a window star was on the sky that night (rule A).
- **Canonical output.** One row per monitored ellipsoid star-window (`A:<source_id>:<anchor>`), per rule-B-eligible
  object-band (`B:<objectId>:<band>`), per rule-C-eligible object-band (`C:...`), and one night-summary row
  (`S:<key>`: alerts, objects, quadrants, area, median limit), written by the kit (sorted by id, 6 significant
  digits). Candidates carry ra, dec, epoch and `source_id` (`gaia_dr4:<id>` for rule A, `ztf:<objectId>` for B
  and C).

## Measured on the test shard `ztfa-20260827`

A short night (2026-08-27 UTC, g band only, 4784 alerts; bright sky, median 5-sigma limit 18.7 mag). It was chosen
because it is small (245 MB) and its alerts carry 12-16 forced-photometry points per band, so rule B is exercised;
an earlier candidate test night (ztfa-20260122, 221 MB, r band only) had at most 5 points per band and quadrant.

| quantity | value |
|---|---|
| download | 245.1 MB (the whole night file), streamed on one connection in 204 s (1.2 MB/s); 0 unreadable members |
| live run (search.py, default streaming) | 205 s wall, 25.2 s CPU (about 20 s of it Avro parsing), peak RAM 112 MB |
| offline rerun from the saved compact alerts (5.3 MB) | 5.7 s wall, 5.1 s CPU, peak RAM 100 MB |
| alerts, objects, mapped quadrants, area | 4784 alerts, 4758 objects (all with forced photometry), 169 quadrants, 126.3 deg^2 |
| rule A | 15 monitored star-windows (all GRB 221009A), 0 alerts on them |
| rule B | 696 eligible object-bands, none with a flat periodic top-hat |
| rule C | 1046 eligible object-bands, all multi-band (the other band detected) |
| candidates | 0 |
| digest | `aaedd2e4445e23dd0f12b3106c2252e41b4bf00c950fb3b843d5c77f6d401ba8` (live run and offline rerun: identical) |

**Scaling to a median night (9.1 GB, about 178,000 alerts at 19.5 alerts per MB):** CPU about 16 min (mostly Avro
parsing), peak RAM well under 2 GB (the footprint keeps a small record per alert), download about 1.9 h at the
1.3 MB/s one connection gave here, or about 15 min at 10 MB/s. The night's tar file is the cost; the analysis is
cheap.

**Whole search (905 nights, 8.40 TB):** about 1.6e8 alerts; about 240 CPU-hours; download time about 1,750
agent-hours at 1.3 MB/s per agent (230 at 10 MB/s). Each night is computed once.

| agents | nights per agent | wall time if the archive keeps up | what limits it |
|---|---|---|---|
| 100 | about 9 | about 18-20 h at 1.3 MB/s each (130 MB/s in total) | archive egress |
| 500 | about 2 | about 4-8 h (650 MB/s in total) | archive egress, the 39 GB nights |
| 2,000 | at most 1 (905 shards) | about 8 h (the largest night) | shard count; 1.2 GB/s from one university server is not realistic |

The archive is one university server. Its rate limits are not published. **At about 40 MB/s in total (about 30
nights at a time), the 8.40 TB take about 2.5 days whatever the number of agents.** A concurrency cap for this
search should be agreed with the archive's operators before launch.

## Threshold calibration (results/calibration_ztfa-20260827.json)

Rule B on scrambled light curves (flux and error shuffled together among the epochs, times fixed, 200 scrambles,
seed 20261209): 1943 object-bands with >= 12 points, 388,600 scrambled light curves, 139,200 of them with enough
high points to fit, **0 false periodic top-hats** at Delta BIC > 30 (95% upper limit 7.7e-6 per scrambled light
curve, below the pre-registered 1e-4). Rule C: 1047 eligible object-bands, none with the other band null. The
pre-registered 31 calibration nights decide both thresholds before the sweep.

## Completeness (results/completeness_ztfa-20260827.md)

Injected into the real forced photometry of the test night's quiet objects (200 per cell):

| single-band flash, recovered by rule C | 1 d | 3 d | 10 d |
|---|---|---|---|
| 17 mag | 0% | 11% | 44% |
| 18 mag | 0% | 8% | 44% |
| 19 mag | 0% | 6% | 34% |
| 19.5 mag | 0% | 4% | 20% |
| 20 mag | 0% | 0% | 5% |

- Rule C needs three good detections on two nights, so flashes shorter than a day are never flagged; ZTF's
  two- to three-night cadence is the main loss.
- **Rule B is almost blind on ZTF alerts**: 0-2% recovery for any period, duty cycle and brightness tested. A ZTF
  packet holds 30 days of forced photometry, 12-16 points per band at best, so a pulse with duty cycle <= 0.2 is
  rarely caught three times on three nights. Rule B is kept because it is the live filter's rule (Rubin packets
  carry 12 months of history); its null result from this replay is not informative.
- Rule A: 91% of the test night's quadrants reached 18 mag, 21% reached 19 mag (a bright night; typical nights
  reach about 20.3 mag). A window star brightening to 18 mag in the difference image makes an alert on almost
  every monitored night.

**Null-result limits** (computed after the sweep from the shard answers): (A) per anchor, the fraction of
monitored star-windows with a good alert < 3 / N_monitored (95%); (C) the rate of single-band flashes lasting
>= 3-10 days, brighter than 19-19.5 mag, < 3 / (monitored deg^2-nights x completeness). The test night alone
monitored 126 deg^2: over 905 nights, if they average about 1500 deg^2 (estimate; to be measured), that is about
1.4e6 deg^2-nights, and a limit of about 2e-6 to 6e-6 flashes per deg^2 per night for 10-day flashes brighter than
19 mag (completeness 34-44%), if nothing is found.

## Star list v0 (ellipsoid_stars.csv.gz)

Built by `python ellipsoid.py build` on 2026-12-10 from Gaia DR4 (192 HEALPix level-2 pixels selected by
source_id range; cuts parallax >= 8 mas, parallax_over_error >= 10, unreliable_astrometry = 'false',
12.5 <= G <= 20.5, then dec >= -32): **322,328 stars, 28,973 star-anchor windows on 27,865 stars** that overlap
2018-06-01 to 2027-12-31 with sigma_t <= 180 d. Median window half-width 30 d (the minimum).

| anchor | windows | median sigma_t | median distance |
|---|---|---|---|
| SN 1987A | 414 | 7.6 d | 33 pc |
| SN 2011fe | 7063 | 9.6 d | 88 pc |
| SN 2014J | 7428 | 7.9 d | 89 pc |
| GW170817 / AT2017gfo | 6029 | 5.4 d | 91 pc |
| GRB 221009A | 4448 | 2.3 d | 89 pc |
| SN 2023ixf | 3591 | 1.5 d | 89 pc |

Dec-band and cone queries kept hitting the anonymous TAP's 60-second job limit; source_id ranges (the table's
primary key) answer in about 20 s per pixel.

## Limitations (honest list)

1. **Download-bound, on one university server.** 8.40 TB, median night 9.1 GB, largest 39 GB. One connection gave
   0.13-1.3 MB/s from this machine at different times; an earlier single-stream attempt stalled for 50 minutes.
   Volunteers need bandwidth or patience; the desk should offer big nights only to machines with room
   (`size_mb` in the plan), and the total rate must be agreed with the archive.
2. **Rule B is not informative on ZTF** (see completeness). It is the live Rubin rule and stays in the code.
3. **Star list v0 is shallow.** Only Gaia DR4 stars within 125 pc. The cone queries for more distant stars did
   not finish within the anonymous TAP's 60-second job limit. The full list (to 1 kpc) is the job of
   core-tool-seti-ellipsoid-crossing-catalogue and must replace v0, by dated amendment, before the sweep. Anchor
   times are first detections or triggers; windows are at least +-30 d, so a day's difference does not matter.
4. **One small test night.** It is bright-sky, g band only and short (4784 alerts against about 178,000 on a median
   night), and was looked at while the rules were designed (the flatness condition of rule B was added after a
   variable star passed the first version on another night's first 477 alerts). Completeness and calibration must be
   measured again on the 31 calibration nights.
5. **One other band.** ZTF's public survey has only g and r, so rule C compares with one band, not two. A source
   that is very red or very blue in its variable light (Miras, carbon stars, some flares) can pass rule C; vetting
   must rule them out.
6. **Footprint from alerts.** Quadrants with fewer than 6 alerts in a night are not counted, so the monitored area
   and rule A's monitored star-windows are slight underestimates (conservative for the limits). IRSA's exposure
   table (ztf_current_meta_sci) would give the exact footprint but needs one more data source per shard.
7. **Own-quadrant forced photometry only.** Points from overlapping fields have different reference images and are
   dropped; this removes up to half of a packet's forced photometry.
8. **Same object on several nights.** An object is re-tested every night it alerts; the write-up keeps the first
   night it is flagged.
9. **No checksums** for the nightly files: a corrupted download that still parses is not detected. Corrupt Avro
   members are counted (`bad_members`).
10. **Placeholders.** `code_url` and `commit`; the plan must be rebuilt from the pinned pipeline, with
    `ellipsoid_stars.csv.gz` added to the pinned files (the kit's pin default covers only *.py, the
    pre-registration, shards.json and requirements.txt).
11. **Fixture licence.** The pytest fixture holds 950 real ZTF alerts (compact fields only, 0.68 MB); ZTF
    data are public, with acknowledgement.

## Licence and credit

Code: Apache-2.0 (LICENSE). ZTF data: acknowledge the Zwicky Transient Facility (NSF and the ZTF partnership) and
the University of Washington alert archive, and cite Bellm et al. 2019 (PASP 131, 018002), Masci et al. 2019
(PASP 131, 018003) and Patterson et al. 2019 (PASP 131, 018001, the alert distribution system). Gaia DR4 data are
CC BY-NC 3.0 IGO (attribution, no commercial use).
