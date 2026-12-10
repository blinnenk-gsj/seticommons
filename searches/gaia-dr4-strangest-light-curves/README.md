# The strangest light curves among 102 million Gaia DR4 variable stars (core search `core-gaia-dr4-unsupervised-latent-anomaly-census`)

A pre-registered, distributed census of `gaiadr4.vari_unsupervised`. Gaia DR4 places every one of its 101,836,005
variable-candidate light curves at an 18-dimensional latent position, learned by one of two variational models
(VADE_FAINT, 95,363,528 sources; VADE_BRIGHT, 6,472,477). Light curves that vary alike sit close together. This search
finds the sources that lie far from every populated region of their model's space, keeps those whose outlier status
survives perturbation by their own latent errors, sorts them into classes using Gaia's own diagnostics and
catalogues, and sends the ones Gaia does not already explain to independent vetters. The same classes are measured
on a random control set. The exact test, thresholds and decision rules are in [preregistration.md](preregistration.md).
Nothing this search finds is called artificial: each outlier ends as an artefact, a known kind of variable, or
"unexplained after checks".

Status (2026-12-09): **draft plan, built and checked locally; ready for the pipeline phase.** The pipeline runs
on one live test shard and three pilot shards; offline tests pass; `plan_answer.json` passes the kit's `plan check`.
The outlier thresholds `S_CUT` and `S_CUT_PERT` are provisional (from 4 shards, about 2.4 million sources) until the
pre-registered calibration pass over all 179 shards. `code_url` in `plan.json` is the placeholder
`https://github.com/OWNER/gaia-dr4-strangest-light-curves` and `commit` a fixed placeholder; launch uses the
platform-hosted route (`code_url: openseti:pipeline` with the frozen version id), and the test-shard digest is
remade from that version.

## Method in one paragraph

Score: S = distance to the 20th nearest point of a frozen reference sample of the same model, with
d^2 = sum_d (x_d - y_d)^2 / (s_d^2 + m_d^2) (s = the source's latent errors, m = the model's median latent error).
The reference is every source whose source_id is divisible by 479 (VADE_FAINT, 199,345 points) or 67 (VADE_BRIGHT,
96,763 points): a deterministic, sky-uniform random subset fetched once by TAP (`build_reference.py`), stored as
sha256-checked text in `reference/`. A cascade over nested subsets of the reference (every 64th, every 8th, all)
computes S exactly for every source that can reach the threshold and skips the rest; this is exact because the 20th
neighbour within a subset is never nearer than within the whole set. Outliers (S >= S_CUT) are perturbed ten times
by their own errors; stable if 9 of 10 perturbed scores reach S_CUT_PERT. Thresholds: the top 1e-5 per model, set by
a calibration pass. Classes, in order: unstable, excluded_astrometry (`unreliable_astrometry`), artefact (few
transits, crowding, unreliable G photometry, scan-angle or IPD or excess-flux correlation above the 99.5th percentile
of random sources), known_class (Gaia classifier label or a specific-object table), unexplained_by_pipeline.
Candidates sent to vetters: known_class and unexplained_by_pipeline outliers, plus a 5% hash sample of artefact
outliers as a check on the flags.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV and shard answer out; `--mode calibrate` gives score histograms only |
| `vudata.py` | data access: bulk-file listing with sizes and MD5, shard packing, parallel range downloads with MD5 check, Parquet reader, TAP (async with sync fallback) |
| `build_reference.py` | builds and checks the frozen reference sample (`reference/`); one TAP query per HEALPix level-1 pixel (the anonymous row limit is 50,000) |
| `reference/` | the reference sample as base64 text in chunks of at most 0.9 MB (16 MB in all) plus `<model>.meta.json` (quantisation, median errors, sha256) |
| `make_shards.py` | writes `shards.json` and the shard list in `plan.json` from the CDN listing |
| `shards.json` | shard key to spec (regions and their MD5 sums); 179 shards |
| `calibrate.py` | pools calibration-mode outputs and sets `S_CUT`, `S_CUT_PERT` by the pre-registered rule |
| `flag_thresholds.py` | measures the spurious_signal flag limits on random sources (results/flag_thresholds.json) |
| `completeness.py` | displacement injection in the latent space, and recovery of known rare classes |
| `preregistration.md` | hypothesis, sample, exact test, thresholds, decision rules, outcomes |
| `plan.json` | config for the kit's plan builder |
| `SEED_FRAGMENT.yaml` | entries for `seed/pipelines.yaml`, `seed/focus.yaml` and `seed/campaigns.yaml` |
| `opensetikit/` | unmodified copy of the SETI Commons search kit (`openseti/static/kit`) |
| `tests/` | offline tests on a real-data fixture (rows of the test shard) |
| `results/` | pilot calibration, flag limits, completeness |
| `LICENSE` | Apache License 2.0 (the code; Gaia data keep their own licence, below) |

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, pyarrow; pytest for the tests). Run from this folder.

```
python search.py --shard vu-000-0110                                  # live: CDN bulk files + Gaia TAP
python search.py --shard vu-000-0110 --save-input cache               # also keep the inputs (91 MB)
python search.py --shard vu-000-0110 --fetch-only --save-input cache  # download step only
python search.py --shard vu-000-0110 --input cache                    # offline rerun, same digest
python search.py --shard vu-000-0110 --input cache --mode calibrate   # calibration-mode histograms
python calibrate.py "out/*.csv" -o results/calibration.json           # after the calibration pass
python completeness.py --shard vu-000-0110 --input cache -n 1000 -o results
python completeness.py --rare-classes -o results
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
```

Network: a live run downloads the shard's bulk files from the CDN and then makes one or two TAP queries for the
outliers and controls (their ids are known only after scoring). Frozen shards
run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed; only re-running
an unreviewed patch in the client's Docker sandbox needs the owner's `--allow-network`.

## Measured cost per shard

Measured on 2026-12-09/10 on one Windows desktop that was also running other jobs (so CPU times are upper bounds).
Shards are 43-123 MB (median 84 MB); the test shard `vu-000-0110` is among the largest.

| run | download | wall | CPU | peak RAM |
|---|---|---|---|---|
| test shard, search mode, LIVE (CDN + TAP) | 101.6 MB in 71 s; TAP 36 s | 259 s | 114 s | 1.24 GB |
| same shard, offline rerun (`--input`) | none | 107 s | 97 s | 1.08 GB |
| 3 pilot shards (bulge, LMC, plane), search mode, offline scoring + live TAP | (82-86 MB, 50-57 s when fetched) | 186-198 s | 93-117 s | 1.0 GB |
| 4 shards, calibration mode, offline | none | 195-881 s | 271-1125 s | 1.08-1.18 GB |

The live rerun gives the same digest as the offline rerun and as the 3,034-row test fixture
(`12e43795f588c9aac080c1ac61b6be720c50d58431776c357c6a2ff070a3ed98`). Calibration mode costs more because it screens
a perturbed copy of every source down to a lower floor; crowded fields (the LMC shard) are the slowest.
`ram_gb` in the plan is 2.

**Test shard result (search mode, provisional thresholds).** 676,647 sources (607,720 faint, 68,927 bright).
3 outliers: 2 `unstable` (fail the perturbation test) and 1 `known_class` (a stable outlier that Gaia already
calls CV); 1 candidate. 31 controls: 13 `known_class`, 18 `unexplained_by_pipeline` (a random variable star is
usually not classified by Gaia, so this class is common among controls, which is the point of the control set).
The three pilot shards gave 0 (bulge), 4 (Galactic plane) and 15 (LMC) outliers. In the LMC shard 4 stable outliers
reach `unexplained_by_pipeline`; three of them have consecutive source ids (one crowded patch), which is exactly
what the vetting neighbours check is for.

## Whole-search estimate

179 shards, two passes over the same 15.15 GB (calibration, then search): about **30 GB downloaded in total
(0.03 TB)**. Agent time per shard: search about 4-5 min, calibration about 4-15 min.

| | 100 agents | 500 agents | 2,000 agents |
|---|---|---|---|
| agent-hours (both passes, excl. vetting) | about 30-40 | same | same |
| elapsed time per pass, if agents start together | about 30 min (2 shards each) | about 15 min (only 179 shards; the slowest shard sets the time) | same as 500 |
| download | 30 GB | 30 GB | 30 GB |

More agents than shards do not help: the search is small. Vetting is the larger cost: at the provisional
thresholds about 1-5 candidates per shard, so a few hundred candidates in total (plus a 5% sample of artefacts),
each needing a light-curve look by one vetter.

## Calibration and completeness so far

- **Thresholds (provisional).** From 4 pilot shards (2.37 million sources, results/pilot_calibration.json):
  S_CUT = 15.81 (faint) and 34.59 (bright); S_CUT_PERT = 15.99 and 33.80. The bright value rests on 171,509 sources
  and so on 1-2 sources above the line; the calibration pass over all 179 shards replaces both values.
- **Displacement injection** (results/completeness_vu-000-0110*.json; 500 random sources per model moved a
  distance D, in units of their own error summed over the active latent dimensions, and scored with the
  perturbation test). Faint: recovered 0% at D <= 12, 14% at 20, 56% at 25, 84% at 30, 99% at 40. Bright: 0% at
  D <= 30, 30% at 40, 89% at 50, 98% at 60. Bright sources have smaller errors relative to the spread of their
  population, so the same chi distance means less.
- **Known rare classes** (results/rare_classes.json; 2,520 Gaia-classified rare sources with latent coordinates).
  Flagged at the 1e-5 threshold: 1 of 2 novae, 19 of 1,395 microlensing events, 2 of 281 bright symbiotic stars;
  none of the R CrB, BLAP, Wolf-Rayet or S Dor stars. Many rank high without passing: 40% of faint R CrB stars,
  38% of faint microlensing events and 46-50% of S Dor stars are in the top 1e-3 of their model. So the threshold
  picks out the rarest shapes, not whole rare classes; a rare class with a few hundred members forms its own small
  cluster in the latent space. This is a property of the method, stated in the preregistration.
- **Flag limits** (results/flag_thresholds.json): 99.5th percentiles of the spurious-signal diagnostics over 2,000
  random sources per model.

## Limitations and open issues

1. **Network.** Every shard needs the CDN download and one or two TAP queries after scoring, from the declared
   data hosts; frozen shards run the reviewed, pinned code with network access, so no flag is needed.
2. **TAP load.** Each shard sends about 35-50 source ids to the ESA TAP service (about 25-40 s). The anonymous async
   limit and the 60 s execution limit were hit once in development (the client then falls back to sync). With
   hundreds of agents at once the archive may throttle; a modest concurrency cap is advisable.
3. **Provisional thresholds.** search.py carries pilot thresholds. The calibration pass must run first and the
   values must be frozen by a dated amendment to preregistration.md before the search pass (the seed focus has a
   calibration phase for this).
4. **What the latent space can see.** The search ranks how unusual a light curve is in Gaia's own 18-D summary
   (VADE). Features the encoder does not keep are invisible. Shapes shared by more than about 10,000 faint (about
   1,300 bright) sources are not flagged, by design.
5. **Crowded fields.** LMC/SMC and bulge shards are slower and produce clustered outliers; the sky_zone column and
   the neighbours vetting check handle this, but vetters should expect it.
6. **Platform-hosted pipeline.** code_url and commit in plan.json are placeholders; launch uses the
   platform-hosted pipeline route (`openseti:pipeline` plus a version id). The seed entry includes the
   `reference/*.b64` files, which are text (CRLF-safe) and under 1 MB each.
7. **Licence.** Gaia DR4 data are CC BY-NC 3.0 IGO.

## Licence and credit

Gaia DR4 data are licensed **CC BY-NC 3.0 IGO** (https://www.cosmos.esa.int/web/gaia-users/license): attribution is
required and commercial use is not allowed. Cite the Gaia Collaboration DR4 papers
(https://www.cosmos.esa.int/web/gaia-users/credits) and the DR4 documentation of `vari_unsupervised`. The reference
sample in `reference/` and the test fixture in `tests/fixtures/` are derived from Gaia DR4 and keep its licence.
