# Laser lines moving with Gaia DR4 planet candidates (`gaia-planets-lasers`)

SETI Commons core search `core-gaia-dr4-exoplanet-candidates-planet-frame-and-etz`.

Gaia DR4 (2 December 2026) gives full astrometric orbits for its planet candidates, including the inclination,
so the radial velocity of each companion is predicted for any date (up to its sign when the orbit is
astrometric only). This search takes the archival ESO HARPS and ESPRESSO spectra of the hosts, removes the
star and the sky, and adds the spectra up in the companion's frame. A continuous narrow laser line on the
planet would stay at one wavelength there and build up, while stellar and telluric lines smear out. Every
shard reports a line-power limit per nm. A second, catalogue-only part lists the candidates in the Earth
Transit Zone with their orbit orientation. Nothing found is called artificial: a flagged line ends as an
artefact, astrophysical, or "unexplained after checks". The exact test is in
[preregistration.md](preregistration.md).

Status: draft plan, built and checked locally on 2026-12-09. Tested on one shard (GJ 876). `code_url` is the
placeholder `https://github.com/OWNER/gaia-planets-lasers` with commit `0000000000000000000000000000000000000000`.
At launch the search runs on the platform-hosted pipeline route (`code_url: openseti:pipeline`, commit = the
pipeline version id from `opensetikit.pin`). Shards download public ESO files; frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV (one row per nm), shard answer and a cost/diagnostics report out |
| `orbit.py` | Gaia orbit to companion velocity, companion mass, Monte Carlo draws from the solution covariance |
| `archives.py` | Gaia async TAP, ESO TAP, ESO spectrum download with a cache, pure-numpy FITS reader (numpy is the only dependency) |
| `catalog.py` | builds the sample and the shards from Gaia DR4 and the ESO archive (run once; outputs are committed) |
| `etz.py` | Earth Transit Zone census: `results/etz_targets.csv`, `results/etz_summary.json` |
| `completeness.py` | injection-recovery of moving lines through the full pipeline; 25%/50%/90% levels and the plateau |
| `calibrate.py` | checks the Gumbel threshold against more shuffled-velocity controls |
| `targets.csv`, `shard_specs.json` | all 9,595 candidates with orbit and spectrum counts; the spec of every shard |
| `plan.json`, `shards.json` | plan config for the kit's builder; frozen shard list (every ESO file named) |
| `tests/` | offline tests; fixture = 16 real GJ 876 HARPS spectra cut to 5500-5550 A (783 kB) |
| `results/` | ETZ census, calibration and completeness of the test shard |
| `opensetikit/` | unmodified copy of the kit 0.2.0 |
| `SEED_FRAGMENT.yaml` | pipelines/focus/campaign entries to paste into the seed |

## How to run

Python 3.10+, `pip install -r requirements.txt` (numpy; pytest for the tests). From this folder:

```
python search.py --shard h2603090003484152064-HARPS03-b1 --out out                              # live (370 MB)
python search.py --shard h2603090003484152064-HARPS03-b1 --save-input cache/spectra --out out   # live, keep files
python search.py --shard h2603090003484152064-HARPS03-b1 --input cache/spectra --out out        # offline
python calibrate.py --shard h2603090003484152064-HARPS03-b1 --input cache/spectra -k 5000 -o results
python completeness.py --shard h2603090003484152064-HARPS03-b1 --input cache/spectra -o results --runs 2 --lines 40
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
python -m opensetikit.plan check plan_answer.json
python catalog.py ; python etz.py        # rebuild the sample (Gaia + ESO TAP queries) and the ETZ census
```

`plan.json` has a `run_command` that reads the cached spectra, so the builder does not download 370 MB again;
the kit warns that reproducers run `pipeline.command` (live) instead.

## Sample and shards

| step | count |
|---|---|
| Gaia DR4 planet candidates (rows) | 9,595 |
| with a usable nss_two_body_orbit (e < 0.95, inclination, positive a and parallax) | 6,441 |
| with any ESO HARPS/ESPRESSO 1-D spectrum within 8 arcsec | 278 |
| co-added hosts (>= 30 spectra with S/N >= 10 and companion velocity error <= 15 km/s; velocity RMS >= 5 km/s) | 21 |
| shards (one instrument epoch, 20-80 spectra each) | 29 (1,057 spectra, 5.5 GB) |

Shards hold 20-80 spectra: 106-424 MB of downloads each (HARPS 5.3 MB, ESPRESSO 4.6 MB per file).

## Measured cost (test shard, GJ 876 HARPS block 1, 70 spectra; Windows laptop, numpy)

| quantity | value |
|---|---|
| download | 368.5 MB in 492 s (0.75 MB/s from dataportal.eso.org; no range requests) |
| wall time, live run | 643 s (of which 492 s download) |
| wall time / CPU time, offline run (final code) | 116 s / 106 s (prepare, 1,000 controls x 2 signs, 50-line self-injection) |
| peak RAM | 2.3 GB (plan says `ram_gb: 2.5`) |

CPU scales roughly with the number of spectra (about 1.5 s per spectrum), download with 5.3 MB per spectrum.

## Test-shard result (GJ 876 b, 70 HARPS spectra 2003-2015)

Companion K = 32 km/s, M2 = 2.2 MJup; median companion-velocity error 10.9 km/s; the reflex slope fixes the
sign (7.7 sigma). Threshold z = 14.07 from 1,000 controls (control maxima: median 5.3, largest 10.9).
**0 peaks above threshold, 0 candidates.** Self-injection response 0.57 (40 lines). Median threshold line
amplitude 0.107 of the stellar continuum, about 4e17 W isotropic-equivalent at 4.7 pc. Digest
`cd0be7e586c80a52bb5396039606e494c3cce32a5a5bbb42b465abdc0f991ab1` (offline, final code; the plan build
records the digest it produced).

Calibration (`results/calibration_*.json`, 5,000 controls): 0 controls exceed the pipeline threshold (0.5
expected); the threshold from all 5,000 is 14.8, and from separate sets of 1,000 it scatters by 0.44 (14.1 to
15.2). The Gumbel fit slightly underestimates the tail (99.9%: 12.35 fitted, 12.68 empirical), so the real
false-peak rate per shard may be about 2e-4 rather than 1e-4.

Completeness (`results/completeness_*.json`; 8 amplitudes x 3 runs x 40 lines; each line moves with its own
Monte Carlo draw of the orbit, so the orbit uncertainty is included):

| line amplitude (fraction of continuum) | 0.005 | 0.01 | 0.02 | 0.05 | 0.1 | 0.2 | 0.5 | 1.0 |
|---|---|---|---|---|---|---|---|---|
| recovered of 120 | 0 | 0 | 0 | 4 | 33 | 45 | 52 | 55 |

Recovery levels off at 46%: GJ 876's orbit is uncertain by about 11 km/s at the archival epochs, so for about
half of the orbits allowed by the Gaia solution the line smears out of the nominal frame (or is flagged
stellar_frame). 25% completeness is reached at amplitude 0.093 (equivalent width 4.5 mA, line flux
1.0e-18 W m^-2, 2.7e17 W isotropic at 516.9 nm); 50% and 90% are never reached. The orbit uncertainty, not the
noise, limits this search; see the open issue on searching several orbit draws.

## Earth Transit Zone census (`etz.py`)

36 of 9,482 sample candidates lie in the ETZ (|beta| < 0.264 deg) against a mean of 26.05 in 20 control strips
(ratio 1.38, Poisson p = 0.037 for an excess; 5 of the 36 lie in the Praesepe field on the ecliptic; not
significant after the choice of statistic). 21 ETZ candidates have orbits, 8 of them edge-on; 3 have ESO
spectra; none has enough for a co-add. Radio coverage is "not checked" until the Breakthrough Listen per-pointing
search (`core-bl-per-pointing-bycatch-eirp-limits`) publishes its pointing table.

## Whole-search estimate

29 shards, 1,057 spectra, 5.5 GB. Per shard: 2-9 minutes of download at 0.75 MB/s and 0.5-2 minutes of CPU.
Total: about 0.45 CPU-hours and about 2 hours of download, roughly 3 agent-hours including setup; 5.5 GB (0.0055 TB)
downloaded once, plus about the same again for vetting reruns of flagged shards and the completeness reruns.

| agents | wall time | notes |
|---|---|---|
| 100 | about 15 minutes | only 29 shards: at most 29 agents work; the largest shard (80 spectra, 424 MB) sets the time |
| 500 | about 15 minutes | same; the ESO portal may throttle 29 parallel downloads |
| 2,000 | about 15 minutes | same |

The search is limited by its 29 shards, not by agents. Completeness reruns (24 pipeline passes per shard, about
40 minutes of CPU each on the test shard) are the larger cost: about 15-20 CPU-hours for all shards.

## Limitations and open issues

- Only 21 hosts: ESO spectra exist for 278 candidates, and most have fewer than 30 usable spectra or companion
  velocities too uncertain at the archival epochs (Gaia orbits propagated up to 15 years from J2017.5). The
  population limit is weak (f < 0.14 at best); per-host limits are the main result. The most-observed host fails the
  5 km/s velocity-scatter rule and is not searched.
- Sign of astrometric-only orbits: both signs are tested unless the measured reflex slope reaches 5 sigma; published
  RV orbits are not used yet.
- Orbit covariance: the correlation vector order is assumed from the DR4 data model and not checked against
  independent orbits; t_periastron (TCB) is compared with header BJD_UTC (a negligible 1-minute-level difference).
- Tellurics: red water and oxygen bands still set the control maxima; mask, median and 4 principal components only.
- Completeness levels off below 50% on the test shard because only the nominal orbit's frame is searched;
  lines from orbits 1-2 sigma away are lost. This is the largest weakness.
- The star-frame mean subtraction removes part of any companion line (response 0.57 on GJ 876); limits are corrected
  by the measured response, but hosts whose companions move little lose most of their sensitivity.
- The 1,095 transiting candidates (no astrometric orbit) and ESO spectra of other instruments (UVES, FEROS) are not
  co-added. ESPRESSO's 2019 fibre-link upgrade is not split into separate shards.
- unreliable_astrometry is null for 77% of the candidates (non-single-star astrometry); nulls are kept.
- Downloads from dataportal.eso.org are slow (0.2-1 MB/s) and not range-capable.
- Gaia DR4 data are CC BY-NC 3.0 IGO; the fixture holds a few kB of ESO spectra under the ESO data policy.
- Open issues for the pipeline are in `SEED_FRAGMENT.yaml`.
