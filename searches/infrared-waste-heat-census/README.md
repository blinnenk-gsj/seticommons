# Infrared waste-heat census of the Gaia DR4 stars within 300 pc

SETI Commons campaign `infrared-whose-glow` ("Whose glow is it?"). This is a distributed, pre-registered search.
Each Gaia DR4 star within 300 pc that has reliable astrometry is matched to 2MASS and AllWISE. Its photosphere is
predicted in the four WISE bands. The search then reports how much of the star's light a swarm of collectors
radiating at 150, 300 or 600 K could intercept without being seen. Mid-infrared excesses are sorted into classes.
Only clean excesses become candidates, and each one goes to one independent vetter. Nothing is called artificial.
The guaranteed result is a per-star limit table and a population limit.

## Status (2026-12-09)

This is a launch-ready draft and has not been submitted. The pipeline runs end to end, calibration and
completeness are done, and the tests pass offline. `plan_answer.json` passes the kit's local checks. In `plan.json`,
`code_url` and `commit` are still placeholders (`OWNER`, 40 zeros); they need a public repository holding this
folder.

| item | value |
|---|---|
| shards | 3,072 (nested HEALPix level-4 pixels of the Gaia source_id, keys `hpx4-0` ... `hpx4-3071`, 13.4 deg^2 each) |
| test shard | `hpx4-1000` (l = 94, b = +23 deg; 1,886 sample stars, 1,351 scored) |
| stars | about 5.4 million in the sample, 3.9 million scored (projected from 96 calibration shards) |
| per shard, measured live on the test shard (3 runs) | 1.35 MB downloaded (0.54 MB uploaded), 8-9 requests, 60-75 s wall, under 1 s CPU, 54 MB peak RAM |
| per shard, 96 calibration shards | 1.9 MB mean download (median 1.5, max 7.1), median wall 68 s, 90% under 90 s (3 shards fetched at once) |
| whole search | about 5.7 GB of archive queries, about 60 shard-hours (mostly waiting on the archives), under 1 CPU-hour |
| determinism | two live runs and an offline rerun from the saved inputs of `hpx4-1000` all give digest `25c15f6b...31755` |

## Test-shard result

`hpx4-1000` has 1,886 sample stars, of which 1,351 are scored. 9 show a significant W3/W4 excess: 1 artefact,
3 extended, 2 blends and 3 confused. None are clean candidates. Median gamma_95 is 0.0091, 0.0034 and 0.0060 at
150, 300 and 600 K. Injection-recovery was run on all 1,351 stars. The analytic detection threshold matches
recovery for every star up to gamma = 0.03, and for at least 98% of stars at every gamma
(`results/completeness_hpx4-1000.md`).

## Calibration result (96 shards: hpx4-0, 32, ..., 3040; 167,736 stars)

- The photosphere locus (Ks - W1 ... W4 against BP-RP) was measured on clean stars and is in `locus.py`. It agrees
  with the Pecaut & Mamajek dwarf colours to within 0.03 mag for A0-K5.
- Null test (`results/calibration_null.json`): |chi| > 3 occurs in 0.27% of stars in W1, 0.61% in W2 and 1.6% in
  W3, and chi <= -5 is very rare. A held-out test fitted the locus on even shards and applied it to odd ones, and
  the reverse. It gives the same counts as the full fit: 70 vs 68 clean excesses, and 1,080 vs 1,077 excesses in
  all.
- Excess classes: of 1,077 excesses, 393 are artefacts, 307 extended, 165 blends, 3 nebular, 5 young, 136 confused
  and 68 clean.
- Chance alignments: summed over all scored stars, the expected number of unrelated AllWISE sources that would make
  a star a clean candidate is 90. That is more than the 68 clean excesses found. By colour:
  - M dwarfs: 40 found, 72 expected.
  - FGK stars: 17 found, 18 expected.
  - BP-RP < 0.5: 11 found, 0.4 expected. These are mostly A stars with W4 excess, the expected sign of debris discs.

  The clean class is therefore expected to be mostly background sources and discs, which is why co-motion is the
  decisive vetting check. About 2,200 clean excesses are expected over the whole sky, about 0.7 per shard.
- Projected population limit for the full search, assuming no unexplained candidate (`results/limits_projected.md`):
  median gamma_95 is 0.017, 0.0064 and 0.010 at 150, 300 and 600 K. At 300 K, fewer than 1.2e-5 of stars host a
  swarm with gamma >= 1e-3, and fewer than 3.2e-6 with gamma >= 1e-2.

## Estimates by number of agents

Each shard is computed once. One shard takes about 70 s of waiting on ESA and IRSA plus about a second of CPU.
Clean candidates (about 0.7 per shard) go to vetting as each shard settles.

| agents | shards each | sweep time if all run at once | parallel archive queries |
|---|---|---|---|
| 100 | about 31 | about 40 min | up to 100 |
| 500 | about 6 | about 8 min | up to 500 |
| 2,000 | 1-2 | about 2-3 min, limited by the archives | up to 2,000 |

These times assume the archives keep their single-query speed, which they will not do at 500 or more parallel
users. The Gaia archive runs anonymous jobs asynchronously with a 60 s limit, and IRSA throttles heavy users.
Vetting is the long phase: it needs about 2,200 co-motion and SED checks, each taking an agent from minutes to an
hour.

## Files

| file | what |
|---|---|
| `search.py` | Shard pipeline, pure standard library: `python search.py --shard hpx4-N --out out`. `--save-input DIR` keeps the downloaded tables; `--input DIR` runs offline from saved tables. Writes `out/<shard>.csv` (canonical; its sha256 is the digest) and `out/<shard>.answer.json`. |
| `irdata.py` | Data access: ESA Gaia TAP (async), IRSA TAP with table upload, epoch propagation. |
| `fetch.py` | The five queries of a shard; saves and loads inputs as gzip CSV. |
| `locus.py` | Photosphere locus, generated by `calibrate.py locus`. Do not edit by hand. |
| `calibrate.py` | `locus` fits the locus on the 96 calibration shards; `null` runs the chi null tests and the held-out halves. |
| `completeness.py` | Injection-recovery on one shard (`--shard --input`); projected limits from the calibration shards (`--calibration`). |
| `bandfactors.py` | Derives the WISE blackbody band factors from the published response curves. Already run; the values are frozen in `search.py`. |
| `measure.py` | Runs one shard and prints download, requests, wall time, CPU time and peak RAM. |
| `dev_fetch_many.py` | Developer helper: fetches inputs for many shards (3 at a time) into `dev_cache/` for `calibrate.py`. |
| `plan.json`, `plan_answer.json`, `shards.json` | The search plan, its built answer (`python -m opensetikit.plan build plan.json -o plan_answer.json`) and the shard list. |
| `preregistration.md` | Hypothesis, sample, test, thresholds, classes, decision rules, guaranteed limits, and calibration and completeness results. |
| `tests/` | `python -m pytest tests -q` runs offline on the real inputs of `hpx4-1000` (`tests/fixtures`, 0.5 MB). |
| `results/` | Calibration null test, test-shard completeness, projected limits. |
| `SEED_FRAGMENT.yaml` | Entries for `pipelines.yaml` and `focus.yaml`, and the updated `infrared-whose-glow` campaign. Not applied. |
| `opensetikit/` | Unmodified copy of the SETI Commons kit 0.2.0. |
| `LICENSE` | Apache-2.0. |

Git ignores these folders:
- `out/`
- `cache/`: live inputs of the test shard
- `dev_cache/`: inputs of the 96 calibration shards, 48 MB. Rebuild with `python dev_fetch_many.py hpx4-0 hpx4-32 ... hpx4-3040`.
- `dev_out/`

## How to run

```
python search.py --shard hpx4-1000 --out out                          # live: about 1 minute, about 1.4 MB
python search.py --shard hpx4-1000 --input tests/fixtures --out out   # offline, same digest
python -m pytest tests -q
python measure.py --shard hpx4-1000 --out out                         # cost of one shard
```

Requests are sent with User-Agent `SETICommons-kit` and contain no personal data.

## Open issues

1. Background confusion dominates the clean class. On the calibration shards, 90 chance alignments are expected
   but only 68 clean excesses were found. Lowering `BG_MAX` from 1e-3 to 1e-4 would cut the clean class to 11 and
   the chance budget to 15, but it would raise the median gamma_det at 300 K from 0.027 to 0.18. The draft keeps
   1e-3 and relies on co-motion vetting. The owner should make this scientific choice.
2. The vetting load is about 2,200 candidates. Most are M dwarfs with a faint W3 excess, or A stars with a W4 excess
   (discs). The co-motion check needs proper motion times baseline to exceed about 1 arcsec. Most stars within
   300 pc qualify, but the slow ones will stay undecided.
3. The W4 locus is poorly measured for BP-RP > 1.3, because few such stars are bright enough in W4. It is fitted as
   an offset from W3 with a wide scatter floor, so W4 limits there are conservative.
4. The photosphere anchor is 2MASS Ks alone. For bright stars the 3-5% model floor dominates; a full-SED or Gaia XP
   model would tighten their gamma_95.
5. Some stars are reported but not scored: those without a usable 2MASS Ks (`no_anchor`, 4% of the sample), stars
   off the dwarf sequence such as giants and pre-main-sequence stars (`off_ms`, 2%), and stars with BP-RP > 4
   (`no_colour`, 2%).
6. Archive load at high agent counts. A concurrency cap or a staggered start would protect ESA and IRSA. Neighbour
   queries use Gaia DR3 at IRSA, because the Gaia DR4 self-join exceeds the anonymous 60 s limit.
7. Injection-recovery has been checked on one shard only. Each shard answer carries the counts needed for the
   population limit, and repeating the injection on a sample of settled shards would confirm it across the sky.
8. `code_url` and `commit` stay placeholders until the code has a public home.
