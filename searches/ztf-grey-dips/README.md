# ZTF grey-dip search (SETI Commons problem `r3-art-multisurvey-achromatic-dips`, first survey: ZTF)

A pre-registered, distributed search of ZTF g and r light curves for aperiodic dips lasting hours to weeks whose
fractional depth is the same in both bands (grey). An opaque body much larger than a dust grain dims every band
equally; R_V = 3.1 dust dims g about 1.4 times more than r. The exact test, thresholds and decision rules are in
[preregistration.md](preregistration.md). Nothing this search finds is called artificial: each dip ends as an
artefact, a known astrophysical event, or "unexplained after checks".

Status (2026-12-09): **ready to launch as a draft plan.** Offline tests pass (22), the test shard was re-run live on
2026-12-09 with the same digest as on 2026-12-07, the shard list covers every g and r file of DR24 exactly once,
and `plan_answer.json` is rebuilt with the platform's kit 0.2.0 and passes `plan check`. The pre-registration
follows the platform's verification model: each shard is computed once, by one volunteer's agent running the
frozen pipeline on its owner's machine after reviewing the code, and every candidate goes to one independent vetter as soon as its shard
settles (AMENDMENTS.md, 2026-12-09). Seed entries for the shared pipeline, the focus and the campaign are in
`SEED_FRAGMENT.yaml`. The repository is private, so `code_url` in `plan.json` is the placeholder
`https://github.com/OWNER/openseti-ztf-grey-dips` and `commit` is a fixed placeholder
(`0000000000000000000000000000000000000000`). Both must be replaced (or the search pinned on the platform with
`code_url: openseti:pipeline` and the frozen version's id), and the plan rebuilt, before launch. Open issues are
listed at the end.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV and shard answer out; dip detector, greyness test, fold and common-exposure tests |
| `ztfdata.py` | bulk shard keys, DR24 Parquet download with MD5 check and cache, g/r pairing and Gaia matching; Gaia DR4 star list by TAP; the per-star IRSA API (debugging only) |
| `calibrate.py` | false-grey-dip rate on epoch-scrambled light curves |
| `completeness.py` | injection-recovery of grey, R_V = 3.1 dust and large-grain dips into real (cached) or synthetic light curves; rate limits |
| `crossmatch.py` | hook for the later comparison with the Gaia DR4 grey-dip search: same source_id or 2 arcsec, windows at most 1 day apart, reported as possible counterparts with a chance-coincidence estimate (AMENDMENTS.md) |
| `preregistration.md` | hypothesis, sample, exact test, thresholds, decision rules, outcomes |
| `AMENDMENTS.md` | dated changes to the pre-registration (cross-survey rule; verification model) |
| `plan.json` | config for the kit's plan builder (25651 shards, test shard `ztf000626-c12`) |
| `shards.json` | written by `plan build` (key to spec; specs are null because the keys name their files directly) |
| `shard_sizes.json` | g + r download per shard in MB (from IRSA's listing; `ztfdata.bulk_shard_sizes`), so the desk offers big shards only to machines with room |
| `opensetikit/` | unmodified copy of the SETI Commons search kit 0.2.0 (`openseti/static/kit`) |
| `tests/` | offline tests on synthetic ZTF-like light curves and synthetic Parquet shards |
| `results/` | calibration and completeness output for the test shard |
| `SEED_FRAGMENT.yaml` | entries to copy into `seed/pipelines.yaml`, `seed/focus.yaml` and `seed/campaigns.yaml` |
| `LICENSE` | Apache License 2.0 (the code; the data keep their own terms, below) |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, pyarrow; pytest for the tests). Run from this folder.

```
python search.py --shard ztf000626-c12               # live: Gaia TAP + IRSA bulk files, inputs cached in ./cache
python search.py --shard ztf000626-c12 --offline     # rerun from ./cache only, same digest
python calibrate.py --shard ztf000626-c12 -k 1000 -o results/calibration_ztf000626-c12.json
python completeness.py --shard ztf000626-c12 -n 200 -o results
python ztfdata.py shards > keys.txt                  # rebuild the shard list (about 1300 directory listings)
python completeness.py --synthetic -n 200 -o results  # no data needed
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

The first build (2026-12-07) was 0.98 MB, under the server's 2 MiB limit. On 2026-12-07 it passed the kit's `plan check` and
`openseti.programme.search_plan_errors` (no errors): tier `timedomain`, 25651 shards, test shard `ztf000626-c12`,
10 vetting checks. Rebuilt on 2026-12-09 with kit 0.2.0 (now also carrying `pipeline.ram_gb` = 3 and every shard's
`size_mb`): 1.39 MB, `plan check` passes, and the server's dry-run check (`POST /api/v1/searches/check`, run
against a test instance of the platform code) answered `{"ok":true,"errors":[],"summary":{"id":
"ztf-grey-aperiodic-dips-g-and-r-gaia-dr4-stars","tier":"timedomain","shards":25651,"test_shard":"ztf000626-c12",
"vetting_checks":10}}`. The shard needs network access (IRSA and the Gaia
archive, declared as data hosts); frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed.

## Design

- **Shards.** IRSA serves ZTF DR24 light curves as Parquet files, one per field, CCD, quadrant and filter
  (`lc_dr24/<0|1>/fieldFFFFFF/ztf_FFFFFF_<zg|zr>_cCC_qQ_dr24.parquet`; 152 996 g and r files, 7.97 TB). A shard is
  one field and CCD with the g and r files of its four quadrants, key `ztfFFFFFF-cCC`; units above 1000 MB in the
  IRSA listing of 2026-12-07 are split into quadrants (`ztfFFFFFF-cCC-qQ`). 25 651 shards (7627 of them quadrants),
  frozen in `plan.json`: median 172 MB, 95th percentile 1.04 GB, largest 3.3 GB. Every file is checked against
  IRSA's `checksum.md5` and cached under `cache/lc_dr24/`.
- **Objects and stars.** Each Parquet row is one ZTF object in one filter, so g and r of one star have different
  objectids: they are paired as mutual nearest neighbours within 1.0 arcsec. Objects with >= 50 epochs define a
  circle that covers the shard; one pinned ADQL query (`search.sample_adql_circle`) returns the Gaia DR4 stars in
  it (G 12.5-16, RUWE <= 1.4, ipd_frac_multi_peak <= 2, Dec >= -31, left-joined to vari_eclipsing_binary). Each star,
  moved to epoch 2021.5 with its proper motion, takes the nearest pair or object within 1.2 arcsec.
- **Good epochs and exposures.** catflags == 0, finite hmjd and mag, magerr > 0 (the bulk files have no limiting
  magnitude, so that cut is dropped). The files have no exposure id: exposures are rebuilt per band by splitting
  the sorted epoch times of the shard at gaps > 20 s (across one CCD the heliocentric correction shifts times by at
  most about 15 s; consecutive exposures are at least about 40 s apart).
- **De-duplication.** Primary (field < 1000) and secondary fields overlap, so a star can be in two shards. Each shard
  reports all its stars; the write-up keeps, per Gaia source_id, the shard with the most good epochs
  (`search.deduplicate`). Two shard rows of one star are not independent confirmations.
- **Load on IRSA.** Plain file downloads, no per-star queries. Each shard is computed once, so the archive serves
  the 7.97 TB once, plus IRSA's 15.8 MB checksum list per shard (see open issues). The per-star API path (`--source api`, `hpx6-N` keys) needed about
  3.9e7 requests and is kept only for debugging.
- **Canonical output.** One row per scored star, columns `search.OUT_COLUMNS`, written by the kit
  (`canonical.write_canonical`, sorted by source_id, 6 significant digits, LF). Missing values are empty fields
  (null), never `nan`: every float passes `search._clean`. Candidates are ranked by Z, ties by source_id, and carry
  `source_id = gaia_dr4:<id>`, `t_start_mjd`, `t_end_mjd`, depths, ratio and both colour statistics.

## How the greyness test works with non-simultaneous bands

ZTF does not observe g and r at the same time (on this shard a g-r switch is a median 2 h apart). The dip is found
in the merged g+r sequence: a run of >= 2 consecutive epochs, each >= 3 sigma low in its own band. Inside the run, a
g epoch and an r epoch are compared only if they are within W = max(0.25 x run span, 3 h) of each other, so both
sample the same part of the dip. With d_g and d_r the weighted depths of the paired epochs:

- `z_grey = (d_g - d_r) / sigma` tests depth ratio = 1;
- `z_dust = (f(d_r) - d_g) / sigma'` tests the R_V = 3.1 prediction f(d_r) = 1 - (1 - d_r)^1.397;
- **grey** = |z_grey| <= 2 and z_dust > 3; **red** / **blue** = z_grey beyond +-3; **single_band**, **unpaired**
  and **untestable** otherwise. A 10% grey dip needs an error of about 1% on d_g and d_r to exclude dust.

## Measured on the bulk test shard `ztf000626-c12`

Field 626, CCD 12 (primary grid). Real data, fetched live on 2026-12-07 and again three times on 2026-12-09.

| quantity | value |
|---|---|
| download | 8 Parquet files (g and r, 4 quadrants), 171 MB, MD5-checked, plus IRSA's checksum list (15.8 MB): 194 MB in all |
| Gaia DR4 sample in the shard circle | 835 stars (one synchronous TAP query) |
| ZTF epochs of matched objects (`n_input_rows`) | 785 149 |
| scored (>= 300 good epochs, >= 50 per band) | 470 stars |
| eligible dips | 179 stars |
| dips with Z >= 12 | 4 (3 `single_band`, 1 `untestable`) |
| candidates | 0 |
| digest | `67f271034b0dfb892aa70d1cf0316a96dc956cac0914a3e96b011280a19d56d7` (all live runs, both download codes, and offline reruns with two numpy versions: identical) |
| wall time | 199-616 s live (253 s with the final code) on a home connection shared with other downloads; 7 s from the cache |
| CPU time | 12-14 s live (MD5 checks included), 7 s offline |
| peak memory | 0.34 GB working set (0.94 GB committed) |

**A large shard.** To size memory and CPU, the quadrant shard `ztf000436-c01-q1` (field 436, Galactic plane; one g
file of 262 MB and one r file of 1163 MB, 1.43 GB, about the 97th percentile of shard sizes) was run on
2026-12-09: 5076 sample stars, 5 253 200 epochs, 3020 scored, 16 dips with Z >= 12 (9 `single_band`, 3 `untestable`,
2 red, 2 blue), 0 candidates, digest `b00c7e5748b05bd195e70e64a57a2a5ab559a8491dcd107e78901be7dfc08537`. CPU 46 s;
peak memory **0.89 GB** working set (1.5 GB committed). The first version of the reader decoded each Parquet file
whole and needed 6.6 GB (8.3 GB committed) on this shard, more than the sandbox's default 8 GB limit allows for the
largest shards; the reader now streams 4096 objects at a time and keeps only the matched ones (same arrays, same
digest; `tests/test_bulk.py`). The 1.16 GB file came at 1.2 MB/s with 8 parallel range requests, against 0.2-0.4
MB/s on one connection, so large files are now read as parallel 8 MB range requests (at most `--threads` = 6
connections per shard).

The first test shard, HEALPix pixel `hpx6-28149` on the per-star API (143 sample stars, 128 scored, 0 candidates,
digest `6c4f6159...ee89`), is kept in `results/` for reference.

## Cost: per shard and for the whole search

Shard list: 25 651 shards (18 024 field/CCD shards and 7627 quadrant shards) covering every g and r file of DR24
exactly once (checked against IRSA's listing: 152 996 files, no file in two shards). Sizes are in `shard_sizes.json`
and in the plan, so the desk offers a shard only to a machine with room for it; agents choose how many to take.

| shard size | shards | data |
|---|---|---|
| < 100 MB | 9944 | 0.37 TB |
| 100-250 MB | 4778 | 0.79 TB |
| 250-500 MB | 5766 | 2.01 TB |
| 500 MB - 1 GB | 3758 | 2.71 TB |
| 1-2 GB | 1199 | 1.62 TB |
| 2-3.3 GB | 206 | 0.48 TB |

Median 172 MB, mean 311 MB, 95th percentile 1.04 GB, largest 3.3 GB (a single quadrant's g and r files; it cannot
be split further without separating g from r).

Per shard (measured above; time scales with the download):

| | test shard (171 MB) | large shard (1.43 GB) | largest (3.3 GB), extrapolated |
|---|---|---|---|
| download | 194 MB | 1.45 GB | 3.3 GB |
| wall time at about 1 MB/s | 3-4 min | about 25 min | about 1 h |
| CPU | 12-14 s | 46-55 s | about 2 min |
| peak memory | 0.34 GB | 0.89 GB | about 2 GB (plan declares `ram_gb` 3) |
| disk while running | 0.2 GB | 1.5 GB | 3.4 GB |

**Whole search.** About 7.97 TB of light curves plus 0.4 TB of checksum lists (15.8 MB per shard, because every
shard starts in a fresh sandbox), so about 8.4 TB downloaded once; about 70-160 CPU-hours; about 2.2e7
de-duplicated scored stars (3.9e7 sample stars from TAP counts x the 56% the test shard scored); one small TAP
query per shard. The work is download-bound: at about 1 MB/s per agent it is about 2300 agent-hours.

| agents working at once | aggregate download | sweep time (one shard per agent at a time) |
|---|---|---|
| 100 | about 100 MB/s (0.8 Gbit/s) | about 1 day |
| 500 | about 500 MB/s (4 Gbit/s) | about 5 hours, if IRSA can serve it |
| 2000 | about 2 GB/s (16 Gbit/s) | IRSA-bound: at 1 Gbit/s from IRSA, about 19 hours whatever the number of agents |

These assume agents that keep working; the 200 calibration shards run first (about 60 GB). Above a few hundred
agents IRSA's bandwidth, not the volunteers, sets the pace (see open issues).

## Threshold calibration (results/calibration_ztf000626-c12.json)

466 scored stars not flagged periodic, 1000 scrambles each (466 000 scrambled light curves, seed 20261207).
**2 grey dips at Z >= 12** (the same 2 at Z >= 15 and 20), **0 at Z >= 30**: 95% upper limits 1.4e-5 and 6.4e-6
false grey dips per star. Under the pre-registered rule this shard alone would move Z_CUT to 30; the decision is
taken on the pooled 200 calibration shards (every 128th frozen key). The API test shard gave 0 in 125 000.

## Completeness (results/completeness_ztf000626-c12.md)

18 000 box dips in the real light curves of 466 host stars at their real epochs (200 per cell; r-band depths).
Fraction recovered as grey aperiodic candidates:

| grey dip | 1 h | 6 h | 1 d | 3 d | 10 d | 30 d |
|---|---|---|---|---|---|---|
| 5% | 0 | 0 | 0 | 0 | 2.0% | 8.0% |
| 10% | 0 | 0 | 0 | 5.5% | 19.5% | 40.0% |
| 20% | 0 | 0 | 1.0% | 15.5% | 33.0% | 49.0% |
| 50% | 0 | 0 | 1.5% | 17.0% | 39.0% | 51.0% |

- Sampling is the main loss: 80% of 30-d, 57% of 10-d, 33% of 3-d, 14.5% of 1-d and 0% of 1-h dips contain two
  epochs. 2% dips are never recovered.
- **R_V = 3.1 dust dips were never called grey (0 of 6000).** Large-grain dust (A_g/A_r = 1.125) was called grey in
  up to 19% of injections per cell: this test cannot tell it from an opaque body.

**Null-result limit (projected, 2.2e7 scored stars), 95%:** fraction of stars with >= 1 grey aperiodic dip in the
7.3-year baseline < 3.4e-7 for >= 10% deep, 30 d; < 7.0e-7 for 10%, 10 d; < 8.8e-7 for 20%, 3 d; < 1.7e-6 for 5%,
30 d; < 1.4e-5 for 20%, 1 d. A 10% dip of a Sun-like star needs an occulter of at least 1.5e17 m^2.

## Limitations (honest list)

1. **Load on IRSA.** About 8.4 TB of file downloads (7.97 TB once, plus the 15.8 MB checksum list per shard). Each
   shard opens at most `--threads` (default 6) connections; a shard can be up to 3.3 GB (95% are under 1.04 GB).
   The cache keeps files for reruns.
2. **False-dip target not met yet.** The bulk test shard gave 2 grey dips at Z >= 12 in 466 000 scrambles
   (1.4e-5 per star), far from 1e-8; Z_CUT is likely to rise to 30 under the pre-registered rule. The 200-shard
   calibration may still miss the target (2e8 scrambles give at best about 1.5e-8).
3. **Two shards.** Completeness, calibration and the projection come from one field/CCD (470 scored stars) and one
   sparse pixel at the Galactic pole. Crowded fields, the Galactic plane and the southern edge (fewer epochs) will
   behave differently. The first shard was used while designing the test, so neither is a blind test.
4. **Single-band runs.** On real data every eligible dip of the test shard was `single_band` or `unpaired`: ZTF
   often takes several exposures in one band within minutes, so outlier runs are mostly in one band. A real grey
   dip needs low epochs in both bands in one consecutive run; a dip interrupted by one normal epoch is split.
5. **Time sampling.** Dips under about 6 h are essentially not covered; 1-d dips rarely.
6. **Colour law.** The R_V = 3.1 ratio uses Pan-STARRS g and r coefficients for ZTF g and r; the large-grain law is
   illustrative. Large-grain dust is nearly grey and is not separated from an opaque body.
7. **Saturation and blends.** G < 12.5 is excluded; ZTF's ~2 arcsec PSF blends neighbours that Gaia resolves. Only
   catflags == 0 is used as an epoch cut (the bulk files carry no limiting magnitude); chi, sharp and per-image artefacts are left to vetting.
8. **Normalisation per object.** Each field/CCD/filter object is normalised by its median; an object with few
   epochs, most of them inside a long dip, hides the dip (objects need >= 20 good epochs).
9. **Reproducibility.** The digest depends on IRSA serving the same DR24 answers and the Gaia archive the same DR4
   rows; a reprocessing by either would change it (each file's MD5 is checked against checksum.md5). Row order does not
   matter (epochs are re-sorted). g/r pairing and Gaia matching are by position and can mis-pair in crowded fields.
10. **Placeholders.** `code_url` and `commit` are placeholders, and the test-shard digest must be remade from the
    published commit. The full-search star count (2.2e7 scored) is an estimate from 48 TAP counts and one shard.

## Licence and credit

ZTF data: acknowledge the Zwicky Transient Facility (NSF and the ZTF partnership) and IRSA, and cite Bellm et al.
2019 (PASP 131, 018002) and Masci et al. 2019 (PASP 131, 018003). Gaia DR4 data are **CC BY-NC 3.0 IGO**
(https://www.cosmos.esa.int/web/gaia-users/license): attribution required, no commercial use. The R_V = 3.1 band
ratio is from Schlafly and Finkbeiner 2011 (ApJ 737, 103), Table 6, Pan-STARRS g and r.

## Open issues (2026-12-09)

1. **Placeholders.** `code_url` and `commit` must be replaced by the published repository and commit, or by
   `openseti:pipeline` and the id of the version frozen on the platform; then rebuild `plan_answer.json` and remake
   the test-shard digest from that code.
2. **IRSA bandwidth.** With hundreds of agents the search could ask IRSA for several Gbit/s. A cap on concurrent
   shards for this search (for example 100 at a time, about 100 MB/s), or a note to IRSA before the sweep, is an
   owner's decision.
3. **Checksum list per shard.** Each shard downloads IRSA's 15.8 MB `checksum.md5` to check its files (0.4 TB in
   all; 9% of the median shard). Shipping the MD5s of the g and r files with the pipeline (about 150 000 lines)
   would remove it; this is a pipeline issue for the agents.
4. **Memory of the largest shards.** Measured up to 1.43 GB shards (0.89 GB peak). `ram_gb` = 3 covers the 3.3 GB
   shards by extrapolation, not by measurement.
5. **TAP queue.** Each shard sends one synchronous query to the Gaia archive. The Gaia DR4 search saw the
   synchronous queue full (HTTP 503) at times; the client retries 6 times with growing waits. An asynchronous job,
   as in the Gaia search, would be more robust at scale.
6. **False-dip rate and blind tests.** Unchanged from the limitations above: the test shard alone would move Z_CUT
   to 30, and the decision waits for the 200 calibration shards.
7. **Changes of 2026-12-09 to the code** (no change to any result: both measured shards give the same digests):
   parallel range downloads with a connection cap, the streamed light-curve reader, the checksum list fetched in
   pieces, and the kit copy updated to 0.2.0. Two offline tests were added (24 pass).
