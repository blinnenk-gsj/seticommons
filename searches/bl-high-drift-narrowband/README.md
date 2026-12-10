# Search for fast-drifting radio signals from fast-spinning planets in Breakthrough Listen (core search `core-bl-0002-high-drift-narrowband`)

A pre-registered, distributed search of the public Breakthrough Listen (BL) GBT data of nearby stars for narrowband
radio signals whose frequency drifts between about 5 Hz/s and 200 nHz x frequency (343 Hz/s at the top of the test
shard, 380 Hz/s at 1.9 GHz, 560 Hz/s at 2.8 GHz). A transmitter on a fast-spinning or close-in planet drifts this
fast; the published BL searches stopped at about +-4 Hz/s. The search uses the mid-resolution 0002 product
(2.861 kHz x 1.06 s), in which such signals do not smear, at about 1/60 of the data volume of the 0000 product.
The exact test, thresholds and decision rules are in [preregistration.md](preregistration.md). Nothing this search
finds is called artificial: each event ends as an artefact, astrophysical, or "unexplained after checks".

Status: draft plan, built and checked locally on 2026-12-09. Test shard run live and offline (identical digest).
`code_url` in `plan.json` is the placeholder `https://github.com/OWNER/bl-high-drift-narrowband` and `commit` is a
fixed placeholder; at launch the search uses the platform-hosted pipeline route (`code_url: openseti:pipeline`,
`commit` = the frozen pipeline version id) and the test-shard digest is re-made from that version.

## Files

| file | what it is |
|---|---|
| `search.py` | the pipeline: one shard in, canonical CSV and shard answer out (`--save-input` / `--input` for offline reruns) |
| `bldata.py` | BL archive access: API query, cadence grouping, HTTP range-read file object for h5py, chunk B-tree reader, range packs |
| `make_shards.py` | enumerates the archive (star-name prefixes), groups cadences, probes file layouts, writes `cadences.json` and `catalog/` |
| `cadences.json` | 2,097 cadences: target, band, the six files (url, md5, size, MJD), channel layout. Part of the pinned pipeline |
| `catalog/` | `rows_0002.json` (all 14,898 GBT 0002 rows seen), `layouts.json` (17 file layouts), `shard_keys.json` (11,112 keys) |
| `calibrate.py` | swapped-role (OFF as ON) run of a shard: the false-candidate rate that fixes the threshold |
| `completeness.py` | injection-recovery of drifting tones in the real data of a saved shard |
| `preregistration.md` | hypothesis, sample, exact test, thresholds, calibration rule, decision rules, outcomes |
| `plan.json`, `plan_answer.json`, `shards.json` | plan-builder config, the built search-plan answer (549 kB, passes `plan check`), shard keys |
| `SEED_FRAGMENT.yaml` | ready-to-paste entries for seed/pipelines.yaml, seed/focus.yaml (with the pipeline question and 4 issues) and seed/campaigns.yaml |
| `opensetikit/` | unmodified copy of the SETI Commons search kit 0.2.0 |
| `tests/` | offline tests (`python -m pytest tests -q`, 10 tests) with a 584 kB real-data fixture; `make_fixture.py` rebuilds it |
| `results/` | completeness and calibration output for the test shard |
| `LICENSE` | Apache-2.0 |

`cache/` (the test shard's saved range packs, 330 MB), `out/` and `dev/` are local working folders, not part of the pipeline.

## How to run

Python 3.10 or newer, `pip install -r requirements.txt` (numpy, h5py, hdf5plugin; pytest for the tests). Run from this folder.

```
python search.py --shard c57457_48006.GJ699.p1                       # live: about 345 MB of range reads
python search.py --shard c57457_48006.GJ699.p1 --save-input cache    # also keep the downloaded bytes (330 MB)
python search.py --shard c57457_48006.GJ699.p1 --input cache         # offline rerun, same digest
python calibrate.py --shard c57457_48006.GJ699.p1 --input cache --out results/calibration
python completeness.py --shard c57457_48006.GJ699.p1 --input cache -o results
python -m pytest tests -q
python make_shards.py --from-rows catalog/rows_0002.json             # rebuild cadences.json and the keys offline
python -m opensetikit.plan build plan.json -o plan_answer.json       # uses run_command (--input cache) for the test shard
python -m opensetikit.plan check plan_answer.json
```

## Data access: what the BL archive offers and what the pipeline uses

Checked on 2026-12-09.

- **API.** `http://seti.berkeley.edu/opendata/api/query-files?target=<name>&file-types=HDF5` (plain HTTP; HTTPS had an
  expired certificate on 2026-12-06/07). A target is required; it is matched as a SQL LIKE prefix (`GJ699` also returns
  `GJ699_OFF`; `_` is a wildcard), at most 10,000 rows per answer, 20-90 s per query whatever the answer size.
  `list-targets` gives 12,087 names. make_shards.py queried 15 star-name prefixes (HIP split into HIP1x, HIP2-9) in
  about 15 minutes.
- **Sample.** 14,898 GBT `gpuspec.0002.h5` files; grouped into 2,097 ON-OFF cadences (ABACAD or A-A_OFF) of 1,157
  stars: 1,021 at L band and 1,076 at S band, 3.13 TB of 0002 files. 17 file layouts (node sets): mostly 262,144 or
  315,392 channels at L band and 315,392 or 351,232 at S band; 8 cadences are 1,048,576-channel 16-node splices.
  C and X band are filterbank (.fil) files of 1.1-1.9 GB per scan and are not in this sample.
- **Files.** HDF5, dataset `data` (n_spectra, 1, n_chans) float32, bitshuffle-LZ4 chunks of 5 spectra x 4,096-65,536
  channels, stored in time order, so one frequency range of one scan is about 56 contiguous byte ranges. The server
  (`bldata.berkeley.edu`) supports HTTP range requests, with about 3 s to first byte per request and 0.2-0.6 MB/s per
  connection from this machine.
- **Reading.** h5py opens a `RangeFile` (a seekable file object over range requests). The chunk B-tree is read level
  by level with parallel requests (h5py's own traversal would fetch the leaves one after another, 63 requests and
  260 s per file), then only the chunks of the part plus one chunk column of margin on each side, with 6 parallel
  requests. `--save-input` stores every byte range read as a "range pack"; `--input` reopens the same HDF5 from it.
- **Shard = one cadence x one part** (about 65,536 channels = 187.5 MHz, a whole number of chunk columns; only parts
  that overlap the analysed band are listed): **11,112 shards**, median 322 MB, 95th percentile 342 MB, largest 883 MB
  (estimated from file sizes), about 3.5 TB in total. Key `c<imjd>_<sec>.<target>.p<part>`, decoded through
  `cadences.json` (so the plan's shard specs are empty and it stays under the 2 MiB limit).
- **Integrity.** The API's md5 is for whole files; partial reads cannot be checked against it (open issue).

## Measured on the test shard `c57457_48006.GJ699.p1`

GJ699 (Barnard's star), L band, MJD 57457 (2016-03-10), ON scans `..._GJ699_0003/0005/0007`, OFF scans
`..._GJ699_OFF_0004/0006/0008`, channels 65,536-131,072 (1,501-1,689 MHz; read 61,440-135,168), 277 spectra per scan.

| quantity | value |
|---|---|
| downloaded | 345.0 MB in 826 range requests (of 1.20 GB of 0002 files for the cadence) |
| wall time, live | 485 s (final code, about 0.78 MB/s); 1,142 s on a first run while another agent downloaded the same files (0.3 MB/s) |
| wall time, offline (`--input`) | 15-37 s |
| CPU time | 28-30 s live, 15-20 s offline |
| peak memory | 1.31 GB |
| drift range | k = 1-35 steps of 9.80 Hz/s, i.e. 9.8-343 Hz/s, both signs |
| hits | 786 (S/N >= 5, local maxima), 503 written (S/N >= 10 or event members) |
| events | 8 (all three ONs, combined S/N >= 10), all class `off` (seen in an OFF scan): Inmarsat 1538-1559 MHz, GNSS 1605 MHz, Iridium 1616 MHz (drift -59 Hz/s) |
| candidates | **0** |
| digest | `1d5e3f9023a60ae19392807a8a95097e9e824665b756c937b501c24f84f30081` (live with the final code, offline from the saved inputs, and by the plan builder) |
| swapped-role calibration | 6 swapped events, 0 swapped candidates at S/N 10, 15, 20, 30 |


S-band check, shard `c57608_18771.HIP105932.p2` (HIP105932, S band, MJD 57608, OFFs HIP105715, HIP105729,
HIP105994; 351,232-channel layout with 5,488-channel chunks; channels 120,736-181,104, about 2,085-2,257 MHz):
325.3 MB in 776 requests, 466 s live (about 0.75 MB/s), 22 s CPU, 1.30 GB peak memory, K_max 51 (to 500 Hz/s),
226 hits, 4 events, all `off`, 0 candidates; digest `5eb8e9c6...` live and offline.

## Completeness (results/completeness_c57457_48006.GJ699.p1.md)

Drifting tones injected into the real ON scans of the test shard (longest clean stretch, 1,626.5-1,670 MHz), about 19
per cell, fixed seed. Columns: nominal per-scan S/N (radiometer S/N from the measured noise of each scan, which agrees
with the radiometer equation to 3-25%); the S/N the pipeline measures is about 0.65-0.8 of it. Recovered = a
candidate event at the injected frequency and drift.

| drift (Hz/s) | 5 | 7 | 10 | 15 | 25 | 50 |
|---|---|---|---|---|---|---|
| -300 | 0/19 | 1/19 | 15/18 | 16/19 | 18/20 | 17/20 |
| -200 | 0/18 | 1/18 | 16/19 | 14/17 | 16/17 | 18/19 |
| -100 | 0/20 | 0/18 | 14/19 | 17/18 | 16/18 | 17/19 |
| -50 | 0/18 | 0/18 | 10/19 | 15/18 | 18/19 | 17/18 |
| -25 | 0/20 | 0/20 | 0/19 | 12/18 | 17/19 | 20/21 |
| -10 | 0/20 | 0/18 | 0/19 | 0/17 | 4/18 | 16/19 |
| -5 | 0/19 | 0/19 | 0/17 | 0/17 | 0/19 | 14/21 |
| +5 | 0/21 | 0/18 | 0/20 | 0/18 | 0/20 | 15/20 |
| +10 | 0/19 | 0/17 | 0/19 | 0/18 | 9/19 | 17/19 |
| +25 | 0/18 | 0/19 | 2/19 | 15/19 | 18/19 | 17/19 |
| +50 | 0/17 | 0/18 | 7/18 | 17/18 | 20/21 | 17/19 |
| +100 | 0/19 | 0/20 | 17/20 | 16/18 | 17/19 | 16/19 |
| +200 | 0/20 | 3/17 | 14/19 | 16/18 | 16/17 | 17/19 |
| +300 | 0/19 | 2/21 | 18/20 | 17/19 | 19/20 | 18/18 |

- Above 25 Hz/s, about 85-95% of tones are found at nominal per-scan S/N 15 or more. The 5-10% plateau loss comes
  from chance OFF-scan values >= 5 inside the wide extrapolation window (checked on a miss: off_max3 = 7.1) and from
  strong interference nearby.
- **Below about 20 Hz/s the search loses most signals**: a tone drifting 1-2 channels per scan sits in one channel for
  much of the scan, and the per-channel median removes it. 5 Hz/s (half a channel per scan) is found only at S/N 50.
  The effective lower edge is about 25 Hz/s, not 4 Hz/s (open issue `bl-hd-pi-slow-drift-normalisation`).
- Sensitivity: nominal per-scan S/N 15 at L band corresponds to a narrowband flux of about 3.7e-24 W m^-2 (GBT SEFD
  10 Jy, 2 polarisations, 293 s per scan), EIRP 1.5e11 W at GJ699 (1.83 pc) and 4.4e12 W x (d / 10 pc)^2; 50%
  completeness at S/N 10 (about 2.4e-24 W m^-2). For a steady tone this is about sqrt(2861 / 2.79) = 32 times the
  threshold of the 0000-product searches; the gain is the drift range.

**Null-result limit (projected).** If every shard settles and nothing is unexplained after checks, with N about 1,150
stars and C about 0.85 (50-343 Hz/s at nominal S/N 15), f < 3 / (N C) = 3.1e-3: fewer than about 1 star in 300 has a
narrowband transmitter above that EIRP drifting at 50-343 Hz/s (L band; to about 560 Hz/s at S band) inside the
searched clean bandwidth (about 430 MHz at L band, 570 MHz at S band) during the observation.

## Whole-search estimate

11,112 shards, about 3.5 TB downloaded in total (each shard once), about 93 CPU-hours (30 s per shard). Each shard is
download-bound. Per-agent wall time per shard is about 345 MB divided by what bldata.berkeley.edu gives one client:
8-19 min at the 0.3-0.8 MB/s measured here, 3 min at 2 MB/s.

| agents | agent-hours (2 MB/s ... 0.3 MB/s per agent; about 1,400 at the 0.75 MB/s typical here) | elapsed if the server keeps up | server rate needed |
|---|---|---|---|
| 100 | 560 ... 3,500 | 5.6 ... 35 h | 200 MB/s ... 30 MB/s |
| 500 | 560 ... 3,500 | 1.1 ... 7 h | 1 GB/s ... 150 MB/s |
| 2,000 | 560 ... 3,500 | 0.3 ... 1.8 h | 4 GB/s ... 600 MB/s |

**The archive server, not the agents, sets the pace**: 3.5 TB from one university web server. At an aggregate 100
MB/s the search takes about 10 hours of downloading however many agents join; at 20 MB/s, 2 days. Hundreds of agents
each opening 6 range connections would be a heavy load on bldata.berkeley.edu (see owner decisions below).

## Limitations and open issues

1. **Slow drifts.** Completeness is near zero below about 20 Hz/s (per-channel median normalisation; k = 0 not
   searched). The pre-registered range "from 4 Hz/s" is in practice from about 25 Hz/s. Issue `bl-hd-pi-slow-drift-normalisation`.
2. **Channel response.** Injections share a tone linearly between two channels; the polyphase response scallops more.
   Completeness may be optimistic for tones between channels. Issue `bl-hd-pi-channel-response` (setigen).
3. **One shard.** Completeness and calibration come from one L-band shard of one cadence, 43 MHz of clean band, about
   19 tones per cell; the pre-registration adds 200 calibration shards and completeness on 10 of them. S band is
   checked only for reading and running (above), not for completeness.
4. **Sample.** The sample is every GBT star cadence the API returns for 15 star-name prefixes, not the published
   1,327-star list of Price et al. 2020, which was not cross-checked (issue `bl-hd-pi-cadence-list`). 36 of the 2,097
   cadences are TESS targets (TIC names). Galaxies, calibrators and C/X band are excluded.
5. **Integrity.** Partial reads cannot be checked against the whole-file md5 (issue `bl-hd-pi-integrity`).
6. **Network.** The pipeline downloads its own data (range requests); frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed. Re-running
   an unreviewed patch in the client's Docker sandbox needs the owner's `--allow-network`; a declared client-side
   download would need the client to implement range packs (the format is in bldata.py: magic, header length, JSON header, bytes).
7. **RFI bands.** Events in listed satellite and radar bands are counted, never candidates; that removes about 30%
   of the analysed band (the census of those events is still published).
8. **OFF veto window.** The window grows with time (3 drift steps x elapsed time), so a chance OFF value >= 5 vetoes
   5-10% of strong real signals. A narrower window would raise the false-candidate rate; the calibration shards
   decide.
9. **Satellite attribution** is a vetting step (public TLE history), not part of the pipeline.
10. **Placeholders.** `code_url` and `commit` are placeholders; the test-shard digest must be re-made from the frozen
    version. `plan_answer.json` was built with `run_command` (`--input cache`), which gives the same digest as the
    live command on the same bytes.

## Owner decisions needed

- **Load on the BL archive.** 3.5 TB of range reads from bldata.berkeley.edu. Ask Breakthrough Listen before launch,
  and cap concurrent shards of this search (for example 20-50 at a time) rather than letting 500+ agents start at once.
- **Lower drift edge.** Accept "25-343 Hz/s" as the claimed range for version 1, or fix the slow-drift normalisation
  before the freeze.
- **Sample definition.** All GBT star cadences in the archive (as built), or only the Price et al. 2020 list.

## Licence and credit

Code: Apache-2.0 (LICENSE). Data: Breakthrough Listen open data (http://seti.berkeley.edu/opendata), Breakthrough
Listen / UC Berkeley SETI Research Center, observed with the Green Bank Telescope; cite Lebofsky et al. 2019
(arXiv:1906.07391) for the data products and the BL papers for the observations. The test fixture is 584 kB of
quantised real BL data. Drift-rate guideline: Sheikh et al. 2019 (arXiv:1910.01148).
