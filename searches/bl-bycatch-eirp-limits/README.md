# Breakthrough Listen bycatch: every Gaia DR4 star in every public beam (core search `core-bl-per-pointing-bycatch-eirp-limits`)

A radio pointing at one star also covers every other star inside the primary beam. This distributed search lists,
for every public Breakthrough Listen (BL) GBT and Parkes pointing, each reliable Gaia DR4 star inside the beam
(`unreliable_astrometry = 'false'`, `parallax_over_error > 5`, within 1.5 x the half-power radius), its distance
(bias-corrected parallax), its offset from the beam centre, the Gaussian beam response there, and the smallest EIRP of
a continuous narrowband signal the observation could have detected from it. Each pointing is marked `published`
(an ON pointing of a cadence searched by Price et al. 2020), `openseti` (searched by a SETI Commons run) or
`unsearched` (threshold only, never a limit). At the end, `merge.py` turns the published rows into a 95% upper
limit on the fraction of stars with a continuous narrowband transmitter above each EIRP. This search produces
limits, not detections; nothing it reports is called artificial. The exact rules are in
[preregistration.md](preregistration.md).

Status: draft plan, built and run on the test shard on 2026-12-09 (see below). Seed entries for the shared pipeline,
a focus and a campaign are in `SEED_FRAGMENT.yaml`. `code_url` in `plan.json` is the placeholder
`https://github.com/OWNER/bl-bycatch-eirp-limits` with a fixed placeholder commit; launch uses the platform-hosted
pipeline route (`code_url: openseti:pipeline`, `commit` = the id of the version frozen on the platform), after which
the plan is rebuilt. `plan_answer.json` was built with a temporary `run_command` that reruns t60 from the saved
inputs (`--input cache`) instead of repeating the 2-hour live run; the live run and the offline rerun give the same
digest, which is the one in the plan.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard (a list of target names) in, canonical CSV and shard answer out |
| `bldata.py` | data access: BL API, file headers by HTTP range requests in 64 kB blocks, at most 1 MB per file (HDF5 via h5py, SIGPROC filterbank), Gaia DR4 TAP (sync, async fallback, retries) |
| `make_shards.py` | writes `shards.json` (and the shard list in `plan.json`) from the frozen target list |
| `merge.py` | publish phase: population limits from the shard answers (`--answers`), or full merged tables from the canonical CSVs |
| `completeness.py` | published-cadence recovery and geometry injection checks |
| `preregistration.md` | question, data, rules, thresholds, status definitions, limits, candidate classes |
| `plan.json` | config for the kit's plan builder |
| `shards.json` | shard key -> {"names": [...]} |
| `data/bl_targets_2026-12-09.json` | the frozen BL `list-targets` output (12,087 entries) |
| `data/position_corrections_2026-12-10.csv.gz` | per-file declination corrections from the pointing audit (`../bl-pointing-audit/corrections.py`) |
| `published/price2020_cadences.csv` | Price et al. 2020 per-cadence tables (target, first-scan MJD, position), from the arXiv source |
| `published/published_events.csv` | events of Enriquez et al. 2017 (Table 3) and the example events of Price et al. 2020 |
| `published/openseti_runs.csv` | (absent in v1) cadences searched by SETI Commons runs |
| `opensetikit/` | unmodified copy of the SETI Commons search kit 0.2.0 |
| `tests/` | offline tests with a small real-data fixture (`tests/make_fixture.py` cuts it from the t60 inputs: 6 names, 208 kB) |
| `results/completeness_t60.json` | completeness checks of the test shard |
| `plan_answer.json` | the plan built by the kit (`plan check`: OK) |
| `SEED_FRAGMENT.yaml` | ready-to-paste pipeline, focus, campaign and issue entries |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, h5py; pytest for the tests). Run from this folder.

```
python search.py --shard t60                          # live: BL API + file headers + Gaia DR4 TAP
python search.py --shard t60 --save-input cache       # also keep the inputs (one gzipped JSON)
python search.py --shard t60 --input cache            # offline rerun, same digest
python completeness.py --shard t60 --input cache -o results
python merge.py --answers "answers/*.json" -o results/merged   # publish phase: limits from shard answers
python merge.py "out/*.csv" -o results/merged                 # or full tables from canonical CSVs
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

A live shard saves its progress to `<save-input or out>/<shard>.partial.json.gz` after each stage and resumes from
it if restarted, so an interrupted shard does not query the archive again. Shards need network (the BL API,
bldata.berkeley.edu / blpd*.ssl.berkeley.edu and the ESA Gaia archive): frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed (only re-running an
unreviewed patch in the client's Docker sandbox needs the owner's `--allow-network`). `plan.json` declares them as `pipeline.data_hosts`
(seti.berkeley.edu, bldata.berkeley.edu, ssl.berkeley.edu for the blpd* hosts, gea.esac.esa.int).

## Test shard t60: result and measured cost

`t60` is 60 target names drawn at random (seed 20261207) from the frozen list: Parkes Galactic-plane multibeam
fields, GBT and Parkes HIP stars, and others. It was run live on 2026-12-09/10 from a home connection in Europe
(Windows 11, Python 3.13). The run was interrupted and resumed several times while archive timeouts were fixed; the
inputs are checkpointed, so no stage was fetched twice. An offline rerun from the saved inputs
(`--input cache`) gives the same digest.

| quantity | value |
|---|---|
| names / files listed by the API | 60 / 3,559 (0 failed names) |
| headers read | 1,364 (3 failed with HTTP 404 on the data host and are dropped) |
| pointings | 428: 31 `published`, 395 `unsearched`, 2 in an unsupported band; 37 with a corrected declination (24 Parkes A, 5 Parkes B, 7 GBT B, 1 GBT F), 279 Parkes pointings flagged `unverified` |
| Gaia DR4 cones / star rows / distinct stars | 376 / 646,522 / 612,787 |
| candidates | 1: Enriquez et al. 2017 event at 1381.21 MHz in HIP82860 (GBT L), which has 74 bycatch stars in the beam; the paper classes it as RFI. It goes to the vetter as `published-event-bycatch`. |
| digest | `98fef8b6a002e63f349adaccede11b747037d46c47fe80f2fd14746bc4243eed` (n_input_rows 3,559; pipeline with the 2026-12-10 position corrections, rerun offline from the saved inputs plus 14 new cones) |
| published cadences recovered | 15 of 15 Price et al. 2020 cadences of the shard's ON targets (before the position corrections, HIP78353 was missing) |
| geometry injection | 65,490 synthetic stars, maximum relative EIRP error 9e-16; the radiometer formula gives 2.04e12 W at 50 pc (Price et al.: 2.1e12 W) |

Measured cost (sum of the stages, network waits included):

| stage | wall time | downloaded |
|---|---|---|
| BL API `query-files`, 60 names | 1,695 s (12-52 s per name) | 1.7 MB |
| file headers, 1,364 range reads | 2,860 s (about 2.1 s each) | 97 MB (71 kB per header on average) |
| Gaia DR4 cones, 377 | about 2,900 s (3-15 s each; 9 dense Galactic-plane cones timed out at 60 s and were re-asked in 4 declination bands) | about 130 MB |
| scoring and writing | 30 s | none |
| **total** | **about 2.1 h** | **about 230 MB** |

CPU time was about 15 minutes over all runs (the process mostly waits on the network). Peak memory was 2.3 GB
while scoring (all star rows are held in memory), so `ram_gb` is 3. The canonical CSV is 156 MB and the saved
inputs 64 MB (gzipped JSON).

## Whole search

242 shards (t60 plus 241 shards of 50 names; 12,086 names). Scaled by names from t60: about **420 agent-hours** of
mostly waiting on the network, about 60 CPU-hours, and about **46 GB downloaded (0.05 TB)**, almost all of it file
headers and Gaia rows. Galactic-plane shards cost more than average, and shards of APF-only or calibrator names
cost almost nothing.

| agents | if every agent runs shards at once | with the recommended cap of 20 concurrent shards |
|---|---|---|
| 100 | about 3 rounds, 5-6 h wall; 420 agent-hours, 0.05 TB | about 21 h wall; same agent-hours and TB |
| 500 | 1 round, about 2 h wall; 420 agent-hours, 0.05 TB | about 21 h wall |
| 2,000 | 1 round, about 2 h wall (only 242 shards exist); 420 agent-hours, 0.05 TB | about 21 h wall |

Running everything at once would put 242 simultaneous clients on the BL API and the Gaia archive, so a cap is
recommended (open issue 2). With more than 20 agents, the cap, not the number of agents, sets the wall time.

## Limitations

- **Thresholds, not new searches.** No spectra are downloaded or searched. A `published` limit relies on the
  original paper's search (Price et al. 2020: S/N 10, drift up to 4 Hz/s, 95% of cadences searched). `unsearched`
  pointings, which are most of the archive (390 of 406 pointings in the test shard), give thresholds and say where
  a future search adds the most stars, but never give limits.
- **Positions are corrected from the pointing audit.** The API and header positions agree with each other, so the
  header comparison cannot catch a wrong position. The pointing audit (`../bl-pointing-audit`) found that southern
  declinations recorded at GBT in 2016-2021 and Parkes in 2017-2021 carry exact sign-conversion errors (for
  example HIP78353 is recorded at Dec -8.4247 instead of -8.2531, 10.3 arcmin away). The pipeline undoes them with
  the audit's per-file table (`data/position_corrections_2026-12-10.csv.gz`) before forming pointings. Southern
  records in those periods that the audit could not check (mostly Parkes Galactic-plane fields and unresolved
  names: 279 of 428 test-shard pointings) keep their recorded position and are flagged `unverified`: their stars
  are listed, they give no limit. Every published pointing is a resolved star, so all of them are checked.
- **System parameters.** SEFDs for GBT C and X, Parkes 21 cm and UWL are provisional (see preregistration.md); the
  beam model is a circular Gaussian with the nominal FWHM. Parkes multibeam outer beams are wider and elliptical.
  Limits use only the GBT L/S and Parkes 10-cm bands of Price et al. 2020, where SEFDs are from the paper.
- **Published samples.** Only Price et al. 2020 cadences and the Enriquez et al. 2017 and Price et al. 2020 events
  are coded. Other BL searches (e.g. the Galactic-plane Parkes survey, later GBT C/X papers, Painter et al. 2025)
  are not yet included (issue `bl-bycatch-more-published-samples`).
- **Double counting across shards.** Limits merged from shard answers count a star once per shard in which a
  published pointing covers it. Shards group names by base name, so a target's own re-observations always share a
  shard; a field star that falls in published beams of targets in different shards is counted twice. Merging the
  canonical CSVs (`merge.py out/*.csv`) counts every star once.
- **Gaia selection.** Only stars with `parallax_over_error > 5` and reliable astrometry are listed, so distant and
  faint stars are under-represented; the selection is the same in every pointing.
- **Archive access.** The BL API answers one `query-files` call in 12-52 s (median about 28 s) and the ESA Gaia
  archive aborts anonymous queries after 60 s; dense Galactic-plane cones (3,000-4,500 stars) sometimes hit that
  limit and are re-asked in declination bands (same rows, same digest).

## Open issues and decisions for the owner

1. **Network.** Every shard needs the BL API, the BL data hosts (range requests only) and the Gaia archive, all
   declared as data hosts; frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed.
2. **Archive load.** Keep at most about 10-20 shards running at once (one request at a time per shard, with pauses
   of 1 s, 0.5 s and 0.5 s between API, header and TAP requests). Ideally ask the BL team before the sweep, since a
   full sweep sends about 12,000 `query-files` calls and over 10^5 header range requests.
3. **Output size.** Canonical CSVs are large for Galactic-plane shards (155 MB for the test shard, 643,296 star
   rows) and stay with the volunteer; the shard answer carries `limit_counts`, which is all the population limits
   need. If the full per-star tables are wanted on the platform, the first-stage artifact (saved inputs, 63 MB
   gzipped for t60) is near the 64 MB artifact cap, so this needs a decision (e.g. a smaller per-star table, or
   no artifact).
4. **RAM.** Peak 2.3 GB on the test shard (all star rows are built in memory); `ram_gb` is set to 3.
5. **Unverified southern positions.** Pointings flagged `unverified` (see Limitations) could be checked from their
   cadence partners or field names; issue `bl-bycatch-pi-commanded-positions` asks for that.
