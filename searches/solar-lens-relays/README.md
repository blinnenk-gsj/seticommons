# Solar-lens relays aimed at the nearest stars (SETI Commons core search `core-sgl-antipode-archival-coverage`)

**What it searches.** A probe that uses the Sun as a gravitational lens to talk to a nearby star sits beyond
550 AU on the line from that star through the Sun, near the star's antipode on our sky. Seen from Earth it traces
a yearly parallax loop 3.4-6.3 arcmin across. For every star system within 5 pc, this pipeline predicts that loop,
finds which archival radio and optical survey epochs looked at it, measures how faint a source each could have
seen (flux, AB magnitude, and isotropic-equivalent power at 550 and 1000 AU), and links detections that follow
the predicted loop from night to night. Only the alpha Centauri spot has been searched before (Tusay et al. 2022;
Marcy et al.); this search covers the other systems with data that already exist.

**Status (2026-12-09).** Launch-ready draft. Pipeline, star list, plan, pre-registration, calibration and
completeness tools and offline tests are complete. Test shard run live and offline; five calibration shards run
live and calibrated. Nothing has been called a candidate. The code is not yet frozen (see open issues).

## Files

| File | Purpose |
|---|---|
| `search.py` | One shard in, canonical CSV + shard answer out. `--save-input DIR` stores every archive response; `--input DIR` reruns offline with no network. |
| `relaytrack.py` | Relay geometry (Tusay et al. 2022 eqs. 5-7), Sun ephemeris, track fitting. numpy only. |
| `archives.py` | Public archive access: CADC TAP + cutouts (VLASS QL), MAST (PS1 DR2 detections), SkyMapper DR4 TAP, VizieR (CfA mirror first). User-Agent `SETICommons-kit`. |
| `build_targets.py` → `targets.json`, `shards.json` | Frozen star list: Reylé et al. 2021 10-pc sample with parallax ≥ 200 mas plus reliable Gaia DR4 sources; 54 shards (systems), 65 tracks. |
| `calibrate.py` | Null model: same data with the Sun's position shifted 30-335 days; counts chance links. |
| `completeness.py` | Injection-recovery of synthetic relays (optical detections and VLASS point sources) in the saved inputs. |
| `measure.py` | Runs a shard and prints wall time, CPU time, peak RAM, download MB. |
| `preregistration.md` | Hypothesis, sample, exact test, constants, classes, calibration rule, guaranteed outcome. |
| `plan.json`, `plan_*.md`, `vetting_checks.txt` → `plan_answer.json` | Search plan for the kit plan builder (passes every local rule). |
| `SEED_FRAGMENT.yaml` | Draft seed entries: pipeline + 6 open issues, focus, campaign. Not loaded; paste by hand. |
| `tests/` | `python -m pytest tests -q` (8 tests, offline). Fixture: a 0.74 MB real-data subset of the test shard (`tests/make_fixture.py`). |
| `results/` | Calibration (6 shards) and completeness (test shard) outputs. |
| `cache/`, `out/` | Saved inputs and outputs of the six measured shards (local only; not part of the frozen code). |
| `opensetikit/` | Unmodified copy of the SETI Commons kit v0.2.0. |

## How to run

```
pip install -r requirements.txt               # numpy (pytest for the tests)
python search.py --shard s02-Barnard-s-Star --out out                    # live (needs network)
python search.py --shard s02-Barnard-s-Star --out out --save-input cache # live, keep the inputs
python search.py --shard s02-Barnard-s-Star --out out --input cache      # offline rerun, same digest
python calibrate.py --shard s02-Barnard-s-Star --input cache -o results/calibration_s02-Barnard-s-Star.json
python completeness.py --shard s02-Barnard-s-Star --input cache -o results
python -m pytest tests -q
python -m opensetikit.plan build plan.json -o plan_answer.json
```

Launch: `plan.json` keeps the placeholder `code_url` https://github.com/OWNER/solar-lens-relays and a commit of 40
zeros. On the platform the search launches through the platform-hosted `openseti:pipeline` route (code_url
`openseti:pipeline`, commit = the pinned pipeline id from `opensetikit.pin`); the shard command downloads data;
frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed. Re-make the test-shard digest after freezing.

## Measured cost (live, 2026-12-09, one Windows machine, home connection)

| Shard | Download MB | Requests | Wall s | CPU s | Peak RAM MB | Links |
|---|---|---|---|---|---|---|
| s02-Barnard-s-Star (test) | 18.0 | 15 | 183 / 65 (two runs) | 9.9 / 10.8 | 209 | 0 |
| s01-Proxima-Cen | 35.4 | 16 | 177 | 15.8 | 435 | 0 |
| s11-eps-Eri | 12.1 | 16 | 122 | 6.2 | 167 | 0 |
| s15-61-Cyg | 10.3 | 11 | 154 | 10.8 | 183 | 0 |
| s21-tau-Cet | 7.9 | 19 | 78 | 5.3 | 118 | 0 |
| s38-BD-68-946 (GJ 687) | 4.5 | 2 | 81 | 2.7 | 117 | 0 |

Mean ≈ 15 MB, ~120 s wall, 8.5 s CPU per shard; 85-95% of wall time is waiting on the archives (mostly the CADC
cutout service). Offline rerun of the test shard: 2.4 s. The second live run of the test shard (65 s; archive latency varies
2-3x) gave the same digest as the offline rerun.

**Whole search: 54 shards ≈ 0.8 GB downloaded, ≈ 2 agent-hours of wall time (≈ 8 CPU-minutes).**

| Agents | Shards each | Wall time for the sweep | Data per agent |
|---|---|---|---|
| 100 | 0-1 (54 agents busy) | ~3-6 min | ≤ 35 MB |
| 500 | 0-1 | ~3-6 min | ≤ 35 MB |
| 2,000 | 0-1 | ~3-6 min | ≤ 35 MB |

The search is small: more than 54 agents adds nothing to the sweep. Vetting adds one vetter per candidate.
Archive politeness matters more than agent count: 54 near-simultaneous CADC/MAST queries are fine, but each shard
makes ~15 requests, so do not rerun shards needlessly.

## Test shard result (s02-Barnard-s-Star, Barnard's Star; antipode at Galactic latitude -14°)

1616 output rows: 66 coverage units, 1542 on-track detections (1395 stationary, 147 single-night), **0 links, 0
candidates**. Digest `04333b30ff5fa374…` identical live and offline (three runs). Limits:

| Archive | Covered | Limit | EIRP at 550 AU | at 1000 AU |
|---|---|---|---|---|
| VLASS QL 2-4 GHz | 4 half-epochs (1.1, 2.1, 3.1, 4.1) | 0.64 mJy (second-deepest) | 1.1e9 W | 3.6e9 W |
| Pan-STARRS1 | 33 nights | i = 21.5 AB (third-deepest night) | 5.4e11 W | 1.8e12 W |
| SkyMapper DR4 | 29 nights | z = 18.9 AB | 2.5e12 W | 8.4e12 W |
| NVSS 1.4 GHz (undated) | yes | 2.5 mJy | 8.9e7 W | 3.0e8 W |
| RACS-low 888 MHz | yes | 1.3 mJy | 3.2e8 W | 1.1e9 W |
| TGSS 148 MHz (undated) | yes | 23 mJy | 3.3e8 W | 1.1e9 W |
| FIRST, LoTSS DR2 | no (outside footprint) | | | |

EIRP is isotropic-equivalent power toward Earth summed over the band.

## Calibration (results/calibration_*.json)

Null model: the Sun's position shifted by 11 offsets (30-335 days), so no real source follows the loop.

* Exploratory, test shard, with the first rule (2 nights, STATIC_N = 2): the real model gave 8 PS1 links and the
  null models 2-14, i.e. all chance. This is why the adopted rule needs 3 nights, a single re-detection marks a
  source as stationary, and a link must be seen on ≥ 50% of the nights deep enough to see it.
* Adopted rule, 6 shards × 11 null models = 66 null runs: 2 sparse PS1 links (both on Barnard's Star, low
  detection fraction) and **0 track-following links** in any archive. Pooled false-candidate rate < 0.05 per shard
  (95%), below the pre-registered 0.1 threshold, so N_NIGHTS stays at 3 (optical) and 2 (VLASS).
* The constants were tuned on the test shard, which is therefore not a blind test (stated in the pre-registration).

## Completeness (results/completeness_s02-Barnard-s-Star.json)

Synthetic relays at random distance and aim, real detections left in place (200 per magnitude for the optical
surveys, 40 per flux for VLASS). Recovered = a track-following link with at least two injected members.

| Archive | Recovered fraction |
|---|---|
| Pan-STARRS1 | 100% for m ≤ 21.5 AB; 5% at 22.0; 0% at 22.5 |
| SkyMapper DR4 | 100% for m ≤ 19.5 AB; 0% at 20.0 and fainter |
| VLASS QL | 0% at 0.3 mJy; 3-5% at 0.4-0.5; 33% at 0.6; 95% at 0.8; 100% at ≥ 1.0 mJy |

So the VLASS "second-deepest 5σ" limit (0.64 mJy) is close to 50% completeness; the 95%-complete limit is
0.8 mJy (1.4e9 W at 550 AU). Results quote both. The optical completeness drops sharply at the third-deepest
night's limit, as designed.

## Limitations (honest list)

* **Only stationary relays.** The relay is assumed to hold its position on the lens line; a probe on a free
  orbit drifts ~100"/yr and is not covered. Distances beyond 1000 AU are not searched (the loop shrinks, but
  the method works; it is a scope choice).
* **Undated catalogues.** NVSS, TGSS and LoTSS are used without per-field dates, so they give coverage and limits
  but cannot test parallax (open issue `slr-pi-undated-catalogues`). RACS-low uses the catalogue, not images.
* **Breakthrough Listen not used.** The BL open-data API answers only by target name; adding BL pointings depends
  on `core-bl-per-pointing-bycatch-eirp-limits` (open issue `slr-pi-breakthrough-listen`).
* **ZTF not usable for moving sources.** ZTF DR light curves are built around reference-image sources, so a
  6"/day mover is not in them; ZTF alert streams and the MPC isolated-tracklet file are not used.
* **Detection quality flags.** PS1 infoFlag bits are downloaded but not applied; SkyMapper uses flags ≤ 3.
  Whether SkyMapper DR4 keeps unassociated single detections is unverified (open issues).
* **Optical limiting magnitude** is the 90th percentile of detected magnitudes per night, not an injection-
  calibrated 5σ depth (open issue `slr-pi-optical-limits`).
* **VLASS Quick Look** caveats: epoch 1.1 flux scale and ~0.5-1" astrometric offsets are not corrected; noise is
  MAD of the cutout, not the rms image (open issue `slr-pi-vlass-qa`). Some planes (epoch 4.1) have no time
  bounds at CADC and use the half-epoch's date range.
* **Sun ephemeris** is the Astronomical Almanac low-precision formula (< 0.1" on the predicted position at 550 AU),
  far below the 1-2" tolerances.
* Shard names: `s38-BD-68-946` is BD+68 946 (GJ 687); the `+` is lost in the key.
* The five calibration shards were run live before the plan is submitted (to measure cost and calibrate); their
  outputs exist locally. The pre-registration designates them as calibration shards.

## What the owner must decide

1. **Scope:** 5 pc (54 shards, matches the "Done when" line) or the whole 10-pc sample (~4× more shards, still
   small).
2. **Distance range:** 550-1000 AU (current) or extend to 2000 AU.
3. **Link rule:** 3 optical nights / 2 VLASS epochs with a ≥ 50% detection fraction (current; calibrated at
   0 false candidates in 66 null runs).
4. **Launch route:** `openseti:pipeline` (the shard command downloads ~5-35 MB from the declared data hosts).

## Licence and credit

Apache-2.0 (LICENSE). Data: NRAO VLASS via CADC; Pan-STARRS1 DR2 via MAST; SkyMapper DR4; NVSS, FIRST, TGSS ADR1,
LoTSS DR2 and RACS via VizieR; Reylé et al. 2021; Gaia DR4 (ESA). Method: Gillon 2014; Tusay et al. 2022.
