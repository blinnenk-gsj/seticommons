# Gaia DR4 grey-dip search (SETI Commons problem `r2-art-gaia-dr4-grey-dips`)

A pre-registered, distributed search of Gaia DR4 per-transit (field-of-view) photometry for aperiodic dips that are
grey: G, BP and RP dim by the same fraction, as an opaque body much larger than a dust grain would cause. Dust makes
BP dip more than RP; spots change colour. The exact test, thresholds and decision rules are in
[preregistration.md](preregistration.md). Nothing this search finds is called artificial: each dip ends as an
artefact, a known astrophysical event, or "unexplained after checks".

Status: draft plan, built and checked locally on 2026-12-07. The repository is private, so `code_url` in
`plan.json` is the placeholder `https://github.com/OWNER/openseti-gaia-dr4-grey-dips` and `commit` is a fixed
placeholder (`0000000000000000000000000000000000000000`). Both must be replaced, and the plan rebuilt, when the code
is published. On the platform the search runs as the shared pipeline `gaia-grey-dips`, pinned by version id; the
launch steps are in the platform's `docs/GREY_DIPS_LAUNCH.md`.

Changed on 2026-12-09 (dated amendment in `preregistration.md`): duplicate transit rows are dropped, and transits
with `transit_acq_flags` bit 12 are rejected. On the test shard the dips above Z_CUT and the candidates are
unchanged; the digest is now `04bd6594ab0c66dfaa5008c3a1402f2512ef361924ae438deba352a1f47321b4`. `calibrate.py`
gained the calibration-shard mode and the pooling step of the 200-shard calibration. The files in `results/` were
made before these changes (136 fewer transits on the test shard; the numbers there are not re-made).

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV and shard answer out |
| `dr4data.py` | DR4 data access: shard key to bulk file, parallel HTTP range reads of Parquet columns, async TAP |
| `calibrate.py` | false-dip rate on time-scrambled light curves: one-shard study, calibration-shard mode (`--out`), the 200 calibration keys (`--keys`) and the pooled Z_CUT rule (`--pool`) |
| `completeness.py` | injection-recovery of grey and dusty dips in real light curves; rate limits |
| `preregistration.md` | hypothesis, sample, exact test, thresholds, decision rules, outcomes |
| `plan.json` | config for the kit's plan builder (33470 shards, test shard `ep-0102-001-003`) |
| `shards.json` | written by `plan build` (key to spec; specs are empty because keys decode directly) |
| `opensetikit/` | copy of the SETI Commons search kit 0.1.0; `plan.py` also passes `pipeline.ram_gb` into the plan |
| `tests/` | offline tests with a 170 kB fixture of real DR4 rows (42 stars of the test shard) |
| `results/` | calibration and completeness output for the test shard |
| `LICENSE` | Apache-2.0, for the code (the Gaia data in `tests/fixtures/` stay under the Gaia licence) |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, pyarrow; pytest for the tests). Run from this folder.

```
python search.py --shard ep-0102-001-003                        # live: CDN bulk file + Gaia TAP
python search.py --shard ep-0102-001-003 --save-input cache     # also keep the inputs (13 MB)
python search.py --shard ep-0102-001-003 --input cache          # offline rerun, same digest
python calibrate.py --shard ep-0102-001-003 --input cache -k 2000 -o results/calibration_ep-0102-001-003.json
python calibrate.py --keys shards.json                          # the 200 pre-registered calibration shards
python calibrate.py --shard ep-0102-001-003 --out out           # one calibration shard (live; --input cache offline)
python calibrate.py --pool calibration_shards.json              # pool the settled shards, apply the Z_CUT rule
python completeness.py --shard ep-0102-001-003 --input cache -n 4000 -o results
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

The built answer is 2.1 MB with the kit's indented JSON, over the server's 2 MiB body limit (HTTP 413). Send it
compact: `python -c "import json;a=json.load(open('plan_answer.json'));open('plan_answer.compact.json','w').write(json.dumps(a,separators=(',',':')))"`
gives 1.34 MB. The dry-run check `POST /api/v1/searches/check?problem=r2-art-gaia-dr4-grey-dips` on the local dev
server answered, on 2026-12-07:

```
{"ok":true,"errors":[],"summary":{"id":"gaia-dr4-grey-aperiodic-dips-per-transit-g-bp-rp","tier":"timedomain",
 "shards":33470,"test_shard":"ep-0102-001-003","vetting_checks":10}}
```

## Data access: what DR4 offers and what the pipeline uses

Checked on 2026-12-06/07 against the archive itself.

- **TAP does not serve per-transit photometry.** `TAP_SCHEMA.tables` lists 120 `gaiadr4` tables; none holds epoch
  photometry. The data model page says the `epoch_photometry` table is reached through DataLink, not TAP.
  `gaia_source` has no `has_epoch_photometry` column (it is in `all_source_flags`).
- **DataLink** (`https://gea.esac.esa.int/data-server/data?RETRIEVAL_TYPE=EPOCH_PHOTOMETRY&ID=Gaia+DR4+<id>&RELEASE=Gaia+DR4&FORMAT=csv`)
  is limited to about 50 sources per anonymous call and 5 concurrent jobs. Every try on 2026-12-07 (5 calls over 4
  minutes, plus `datalink/links`) returned HTTP 503, so it is not verified. At 50 sources per call, one shard's 3000
  stars would need 60 calls, and the 8e7-star search 1.6 million calls: not practical.
- **Bulk files are the scalable path.** `https://cdn.gea.esac.esa.int/Gaia/gdr4/Photometry/EpochPhotometry/` holds
  33470 VOParquet files, 7.07 TB in total (`_data_file_sizes.txt`; mean 211 MB, median 221 MB, the last file of each
  region smaller). One row per transit, 23 columns (`source_id`, `transit_id`, `g_obs_time`, `g_flux`, `g_flux_error`,
  `bp_flux`, `rp_flux` and their errors, magnitudes, `transit_acq_flags`, `transit_proc_flags`, per-CCD flag arrays).
  Times are TCB days since JD 2455197.5. Paths are
  `data/region=<R>/sector_<S>/EpochPhotometry_<R>_<S>_<F>.parquet`. `R` is a nested HEALPix pixel written as a path:
  base pixel `0-9AB`, then one digit 0-3 per level (levels 2-6 occur: 957, 6308, 11239, 12415 and 2551 files). Within a
  region the files are in source_id order with contiguous, non-overlapping ranges (checked on region `0102`, 14 files,
  3.75 million rows each in 2 row groups). The footer statistics give each file's source_id range, and that range
  lies inside the HEALPix pixel's range of the source_id encoding.
- **Shard = one bulk file**, key `ep-<R>-<S>-<F>` (for example `ep-0102-001-003`). The key decodes to the file path, so
  no shard spec is needed. Because every file holds about the same number of rows, shards are the same size
  wherever they are on the sky. The kit's `sky` level-n shards would not line up with the files.
- **Reading.** The pipeline fetches the Parquet footer, then only the 11 column chunks it needs, as parallel HTTP range
  requests (6 threads, 8 MB pieces, retries on 429/5xx). It then runs one asynchronous TAP job that fetches the sample
  for the file's source_id range: `gaia_source`, left-joined to `vari_eclipsing_binary` and `ap_xp`. The synchronous
  TAP queue was often full (HTTP 503 "maximum number of synchronous queued jobs (150) reached"); asynchronous jobs
  completed in a few seconds.
- **Error renormalisation.** DR4 epoch flux errors are known to need renormalisation (DR4 known issues). The
  pipeline adds ESA's additional flux errors (G-FoV, BP, RP tables from
  https://www.cosmos.esa.int/web/gaia/dr4-coefficients-for-photometric-error-renormalization) in quadrature, and also
  measures each star's excess scatter.

## Measured on the test shard `ep-0102-001-003`

The file `data/region=0102/sector_001/EpochPhotometry_0102_001_003.parquet` (HEALPix level 3, pixel 18; median
position RA 61.7, Dec +28.3, b = -17.4, the Taurus direction).

| quantity | value |
|---|---|
| file | 231.6 MB, 3 750 038 transit rows, 111 230 sources |
| downloaded | 98.5 MB in 20 range requests (42% of the file), 22.8-29.2 s; one TAP job 6.6-9.7 s |
| sample (G 10-16, RUWE <= 1.4, ipd_frac_multi_peak <= 2) | 3124 stars, 248 674 transit rows |
| scored (>= 20 good transits) | 3121 stars (693 of them catalogued variables) |
| good transits (duplicates and acquisition bit 12 removed, 2026-12-09) | 219 735 (45 duplicates and 91 bit-12 transits fewer than before) |
| eligible dips (>= 2 consecutive 3-sigma transits, depth >= 1%) | 111 stars (113 before 2026-12-09) |
| dips with Z >= 12 | 10: 4 grey, 1 red, 1 blue, 1 g_only, 3 untestable |
| candidates | 0. The 4 grey dips are catalogued eclipsing binaries; all 4 also fail the fold test, and 1 also fails the common-epoch test |
| digest | `04bd6594ab0c66dfaa5008c3a1402f2512ef361924ae438deba352a1f47321b4` (2026-12-09, offline from inputs saved by a live run that reproduced the earlier digest `72409b68...`) |
| wall time | 32-45 s per live run on a home connection (about 0.4 MB/s per connection, 3-4 MB/s with 6 parallel ranges); 3.3 s offline |

A single connection to the CDN gives only about 0.4 MB/s from this machine. The parallel range reads are what make
a shard take under a minute.

**Full search, estimated by scaling the test shard:** 33470 shards; about 3.0 TB downloaded per pass (42% of
7.07 TB; each shard is computed once); about 8e7 scored stars (catalogued variables included)
(2428 x 121.8e9 / 3 750 038); CPU about 3 s per shard after download (about 30 CPU-hours in total). Each shard
sends one small asynchronous TAP job.

## Threshold calibration (results/calibration_ep-0102-001-003.json)

2428 non-variable stars, 2000 shuffles of transit order each (4.86 million scrambled light curves, seed 20261207).
At Z >= 12 the scrambled light curves gave 1099 untestable, 408 g_only, 38 red and **0 grey** dips. That bounds the
false-grey-dip probability at < 6.2e-7 per star (95%). The shard has 8 single-transit grey outliers in 171 186
transits. Extrapolating from them gives about 1.0e-7 false grey dips per star (95% upper limit 3.7e-7), roughly 10 per
10^8 stars. **This does not meet the problem's target of < 1 per 10^8 stars.** Raising Z_CUT barely helps (5.8e-8 at
Z_CUT = 20): the false grey dips come from rare, large single-transit grey events, not from Gaussian noise. The
pre-registration therefore fixes a calibration on 200 more shards before the full search and a rule for what
happens if the target is still missed.

**Catalogued variables in the 200-shard calibration (found 2026-12-09).** The pre-registered calibration scrambles
catalogued variables too, because they can now be candidates. On the test shard that changes the result
completely: the 2428 other stars give 0 grey false dips in 2.43 million scrambled light curves, but the 693
catalogued variables give 2217 at Z >= 12 (1226 at Z >= 30), all from 12 stars. Scrambling an eclipsing binary puts
its eclipse points next to each other, and the calibration skips the fold test that would remove a periodic dip.
Applied as written, the rule would keep Z_CUT = 12 and report about 7e-4 false grey dips per star. `calibrate.py
--pool` therefore reports the rule both ways (all stars, and stars that are not catalogued variables) and flags the
difference. Which one applies is a decision for the maintainers, to be recorded as a dated amendment before the full
search.

## Completeness and limits (results/completeness_ep-0102-001-003.md)

504 000 injected box dips in real light curves of 2425 clean stars of the test shard, at their real transit
times. The grid is 7 depths x 6 durations x 3 colour laws x 4000 injections. Each dip starts uniformly over the
66-month window.

| grey dip, recovered as candidate | 1 d | 3 d | 10 d | 30 d |
|---|---|---|---|---|
| 2% | 0.1% | 0.3% | 0.8% | 2.3% |
| 5% | 0.5% | 1.1% | 3.2% | 8.6% |
| 10% | 0.9% | 2.2% | 6.2% | 16.1% |
| 50% | 1.0% | 2.5% | 7.2% | 18.8% |

- Gaia's time sampling is the main loss. Only 1.2% of 1-day dips and 25% of 30-day dips cover two good transits.
  Of those that do, about 64% of 10% dips are recovered.
- Dips shorter than the 106.5-minute field-of-view pair spacing are never recovered.
- At G 15-16 the colour test can decide only for dips of about 10% or deeper. At G < 13, 2% dips are recovered
  almost as often as deep ones.
- ISM-like dust dips are called grey in at most 0.4% of injections per cell.
- Large-grain dust (lambda^-0.4) is called grey in up to 7% of injections per cell. Large-grain dust is nearly grey,
  so this search cannot tell it from an opaque body.

**Null-result limit (projected for the full search, about 7.9e7 stars), 95%:**

| dip | fraction of stars with >= 1 such dip in 66 months | rate per star per year |
|---|---|---|
| >= 10% deep, 30 d | < 2.4e-7 | < 4.7e-8 |
| >= 10% deep, 10 d | < 6.2e-7 | < 1.2e-7 |
| >= 10% deep, 1 d | < 4.5e-6 | < 9e-7 |
| >= 2% deep, 30 d | < 1.7e-6 | < 3.3e-7 |

For a Sun-like star, a 10% dip needs an occulter of at least 1.5e17 m^2, and a 2% dip at least 3.0e16 m^2. On the
test shard alone (2428 stars), the limit for 10%-deep, 30-day dips is < 7.7e-3.

## Limitations (honest list)

1. **False-dip target not met.** The scrambled-light-curve extrapolation gives about 1e-7 false grey dips per star,
   not < 1e-8 (see above). The estimate rests on 8 grey outliers in one shard.
2. **One shard.** The completeness, calibration and the 7.9e7-star projection come from one shard at b = -17 in
   the Taurus direction. Crowded fields and the Galactic plane will behave differently. The shard was also used
   while designing the test (the bit-13 flag decision, the common-epoch test and the colour-test order), so it is
   not a blind test.
3. **Injection count.** 5e5 injections on one shard, against the problem's 10^6 across magnitude and sky position.
   Completeness is tabulated against depth, duration and magnitude, but not yet against sky position.
4. **Time sampling.** Gaia visits a star in groups of a few transits about 70 times over 5 years. Dips shorter than
   about 2 hours, and most dips shorter than a few days, fall between visits.
5. **Sample.** G = 10-16 only (the BP/RP per-transit precision sets the faint end), RUWE <= 1.4 and isolated
   sources. Catalogued variables (any `phot_variable_best_class`, or membership of `vari_eclipsing_binary`) are not
   excluded (decision of 2026-12-07): a grey, non-periodic dip in at least two transits stays a candidate, flagged
   `known_var`, and vetters must show the catalogued variability explains that dip. On the test shard the four grey
   dips of catalogued eclipsing binaries all fail the fold test, so the result is unchanged (0 candidates, same digest).
6. **Bright stars.** Processing flag bits 12-13 (anomalously low or high samples) are ignored: bit 13 is set on
   99-100% of the transits of G < 12 stars, and bit 12 is rare (at most 0.7% per magnitude bin) and not significantly
   more often low. Saturation artefacts at the bright end rely on the colour and common-epoch
   tests and on vetting.
7. **Scan-angle systematics.** The scan angle is not in the epoch photometry. Scan-angle-dependent blending is
   checked only at vetting, through `commanded_scan_law`.
8. **Colour laws.** Dust laws are power-law approximations at the Gaia pivot wavelengths. The large-grain law is
   illustrative.
9. **Integrity.** The bulk folder's `_MD5SUM.txt` covers whole files only. Partial range reads cannot be checked
   against it; Parquet decoding fails on a corrupted read, but a silent bit flip in a value would not be caught.
10. **Access not verified.** DataLink returned only HTTP 503 during this work, so the DataLink route is not
    verified. The bulk CDN and asynchronous TAP worked.
11. **Placeholders.** `code_url` and `commit` are placeholders, and the test-shard digest must be remade from the
    published commit. The TAP sample query depends on the archive serving the same DR4 tables. A table
    correction by ESA would change digests.
12. **Fixture licence.** The pytest fixture holds real Gaia DR4 rows (170 kB). They may be redistributed only under
    the Gaia licence.

## Licence and credit

The code in this folder is licensed under Apache-2.0 (`LICENSE`), like the rest of the platform.

Gaia DR4 data are licensed **CC BY-NC 3.0 IGO**
(https://www.cosmos.esa.int/web/gaia-users/license; also `Gaia/gdr4/_license.txt` on the CDN). This means
attribution is required and commercial use is not allowed. Cite the Gaia Collaboration DR4 papers
(https://www.cosmos.esa.int/web/gaia-users/credits). The additional-error coefficients in `search.py` are from
"Gaia DR4 coefficients for photometric error renormalisation" (ESA/Gaia/DPAC/CU5, S. Ahmed and D. W. Evans). Their
derivation is in Evans et al., "Gaia Data Release 4: Photometric calibrations and catalogue".
