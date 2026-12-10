# Radio pulses that sweep the wrong way in Breakthrough Listen data (bl-negative-dm-pulses)

SETI Commons core search `core-bl-0001-negative-dm-pulses`. Status: **launch-ready draft** (pipeline version 1,
not frozen; pre-registration not yet binding). Nothing has been run beyond the test shard, two pulsar control
scans, the calibration and the injection tests listed below.

## What it searches

Interstellar plasma always delays low radio frequencies (dispersion measure DM > 0), and for a star within a few
hundred light years the delay is tiny (DM of a few pc cm^-3). A broadband pulse that sweeps upward in frequency
(DM < 0), or sweeps far more than the star's line of sight allows, has no plasma explanation. The search looks for
such pulses in the Breakthrough Listen GBT 0001 product (366 kHz x 349.5 us) of every L-band and S-band ON scan of
the stars in Price et al. 2020: 6,128 scans of 1,128 stars (2,886 L, 3,242 S), observed 2016-2019.

Per shard (one time segment of one scan, about 70-100 s):

1. Read the file's HDF5 header and B-tree, then only the compressed chunks of the segment (plus a margin of the
   full sweep at |DM| = 1000 + 0.4 s) for the 2048 channels nearest 1500 MHz (L) or 2300 MHz (S), by parallel
   HTTP range requests; decode bitshuffle/LZ4 with numpy + lz4 (`bldata.py`).
2. Sum 4 samples (1.398 ms); per 8192-sample block, normalise each channel, clip, mask impulsive channels and
   remove the common mode with a gain per channel (zero-DM filter).
3. FDMT over DM 0..1000 on the data and on the time-reversed data (negative DM); boxcars 1-64 samples
   (1.4-89 ms); S/N >= 7 events are clustered in time (`dedisperse.py`, `search.py`).
4. Classes: negative (DM < -max(1, 3 sigma_DM)), excess (DM > 0.2 d_pc + 3 sigma_DM), plasma (the rest).
5. Negative/excess clusters with S/N >= 8 are re-measured by brute-force dedispersion: full-band S/N >= 6.5,
   S/N minus mirror-DM S/N >= 3 (sweep direction), and broadband (3 of 4 sub-bands at S/N >= 2, none holding
   > 70% of the power). Survivors are candidates and go to one independent vetter. More than 20 in a shard is a
   storm: only the brightest is sent, with the count.

Nothing is ever called artificial; the top class after vetting is "unexplained after checks". The full rules are
in `preregistration.md`.

## Files

| File | Purpose |
|---|---|
| `search.py` | One shard in, canonical CSV (`out/<shard>.csv`) and shard answer out; `--save-input DIR` / `--input DIR` for offline runs |
| `bldata.py` | Data access: BL API, HTTP range reads with retries and resumable pieces, HDF5 header/B-tree parsing, bitshuffle/LZ4 decoding, SIGPROC reader |
| `dedisperse.py` | FDMT, normalisation and zero-DM filter, brute-force dedispersion |
| `catalog.py` | Builds `targets_price2020.csv`, `scans.csv`, `psr_scans.csv`, `keys.txt` and `shard_sizes.json` from the API |
| `calibrate.py` | False-candidate rate from channel-scrambled data (also the command of the calibration-phase shards) |
| `completeness.py` | Injection-recovery of dispersed pulses in real data |
| `scans.csv`, `psr_scans.csv` | Scan tables (url, size, md5, star distance); the pipeline needs them, so the pipeline `include` lists them |
| `plan.json`, `plan_answer.json`, `shards.json` | Kit plan config, built plan answer, shard list |
| `results/` | Calibration and completeness outputs, `scans_missing.txt` |
| `tests/` | `python -m pytest tests -q` (real-data fixtures, 0.6 MB) |
| `dev/` | Development scripts and logs (measurement, diagnostics, `make_plan.py`) - not part of the pipeline |
| `opensetikit/` | Unmodified copy of the kit (v0.2.0) |

## How to run

```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
python search.py --shard bl57457_48006_0003-1 --out out            # live: downloads about 350 MB
python search.py --shard bl57457_48006_0003-1 --save-input cache --out out
python search.py --shard bl57457_48006_0003-1 --input cache --out out   # offline, same digest
python calibrate.py --shard bl57457_48006_0003-1 --input cache -o results/cal.json
python completeness.py --shard bl57457_48006_0003-1 --input cache -o results
python -m pytest tests -q
python dev/make_plan.py && python -m opensetikit.plan build plan.json -o plan_answer.json
```

Shards need network: the pipeline downloads its own byte ranges, and frozen shards run the reviewed, pinned code on the volunteer's machine with network access, so no flag is needed. For
launch, use the platform-hosted pipeline route (`code_url: openseti:pipeline`, commit = pinned pipeline id);
`plan.json` still carries the placeholder `https://github.com/OWNER/bl-negative-dm-pulses` and a zero commit.

## Measured cost per shard

Test shard `bl57457_48006_0003-1` (GJ699, L band, segment 2 of 4, 73.3 s owned), on this machine:

| | live run | offline re-run (final code) |
|---|---|---|
| download | 349 MB in 94 range requests | - |
| fetch time | 656 s (index 19 s + data 637 s, about 0.55 MB/s with 8 connections) | - |
| wall time | 879 s | 345 s (other jobs running) |
| CPU time | 127 s | 149 s |
| peak RAM | 1.48 GB | 1.47 GB |

Pulsar control segments took 240-490 s of CPU (hundreds of bright clusters to re-measure). RAM is set to 2 GB in
the plan.

## Total size and whole-search estimate

17,839 shards; per-shard download median 345 MB (96-416 MB) plus about 7% margin; **about 6.5 TB** in total.
One shard costs about 13 agent-minutes at the measured 0.55 MB/s (11 min download, 2-3 min CPU), so the sweep is
about **3,900 agent-hours** (plus 100 calibration shards x 4 scrambles, about 60 agent-hours).

| agents | shards each | wall time if the archive keeps 0.55 MB/s per agent | archive throughput needed |
|---|---|---|---|
| 100 | 178 | about 39 h | 55 MB/s |
| 500 | 36 | about 8 h | 275 MB/s |
| 2,000 | 9 | about 2 h | 1.1 GB/s |

The archive's total bandwidth is unknown and will probably cap the larger fleets: at 50 MB/s aggregate the
download alone takes about 36 h whatever the number of agents. Agents with faster links finish shards faster.

## Results so far

- Test shard: 1 cluster (plasma class), 0 negative or excess clusters, 0 candidates, 1.4% of channels masked.
  Digest `3e5b61593a334c0b15c1ab4f4b0b0d6ba18716e97ef52736e5574e0f1d9987fa` (offline re-run of the saved input; the plan builder reproduced it).
- Positive controls (pulsar diagnostic scans, run with the final code from saved inputs):
  - B1933+16 (`bl57972_09448_0001-1`, 8-node L file, catalogue DM 158.5): 279 excess-class clusters at DM
    157.3-161.3, all passing the re-measurement, so the shard is a storm (top one sent); no negative candidate
    (3 negative clusters, all below S/N 8). 491 s CPU alone, 729 s when sharing the machine; 1.49 GB RAM.
  - B0329+54 (`bl57899_73119_0048-0`, 8-node L file, 64% of channels masked, catalogue DM 26.8): brightest
    pulses at DM 24-31 (S/N up to 98), 43 excess candidates, a storm; 42 negative-class clusters at DM about -3
    to -4 near bright pulses (S/N up to 23), all rejected by the broadband test; no negative candidate.
    353 s CPU, 1.55 GB RAM. Download of this segment was 209 MB.
- Calibration (test shard, 4 channel scrambles): 1 cluster in total (one negative-class cluster at S/N 8.8 that failed the re-measurement), 0 false candidates at every cut (95% upper limit 0.75 per shard from 4 trials; the calibration phase needs 400). `results/calibration_bl57457_48006_0003-1.json`.
- Completeness (test shard): 160 injections (2 per cell; few per cell, so each number is rough). For DM -300, -30 and +100 and widths 1.4-22 ms, pulses at injected S/N >= 10 are recovered in 45 of 48 injections where the class rule allows them (S/N 14-20: all 32), and about half at S/N 8. In fluence (nominal SEFD 10 Jy): about 0.1 Jy ms for 1.4 ms pulses, 0.2 Jy ms for 5.6 ms, 0.4-0.5 Jy ms for 22 ms. Not recovered: 89 ms pulses at any S/N tested (detected sometimes, never as candidates), 22 ms pulses at DM -30 (a sweep of 45 samples is shorter than 3 widths, so they are plasma class by design), and at DM -5 everything except 1.4 ms pulses at S/N >= 14. `results/completeness_bl57457_48006_0003-1.md`.

## Limitations and open issues

- **Network.** Every shard downloads its own byte ranges (declared data hosts; only re-running an unreviewed patch in the Docker sandbox needs `--allow-network`).
- **Slow archive.** 0.2-0.3 MB/s per connection; download is about 80% of the shard time.
- **No md5 for segments.** The API's md5 covers whole files; segment reads cannot be checked against it.
- **Line-of-sight DM bound** is max(1, 0.2 d_pc) (n_e = 0.1 cm^-3 over twice the distance), not NE2001/YMW16 as the
  core search asks; it is more generous, so fewer pulses are called excess. Rows without a distance use 100 pc.
  Distances are from Price et al. 2020 (Hipparcos-era), not Gaia DR4.
- **Flux scale is nominal.** BL 0001 data are not flux-calibrated; fluences use SEFD 10 Jy (L) and 12 Jy (S).
- **Resolution.** 1.4 ms after summing 4 samples; pulses shorter than about 1 ms lose S/N.
- **Small |DM| and wide pulses.** The negative class needs a sweep longer than 3 pulse widths, and the zero-DM
  filter removes pulses with little sweep, so wide pulses at |DM| below about 30 are rarely recoverable.
- **Bright pulsars** leave negative-class residues near their pulses (42 clusters, S/N up to 23, in the B0329+54
  control). The broadband test removed them all there; vetting must still check for a much brighter positive-DM
  source in the same segment. Storm segments (many real pulses) cost up to about 12 CPU minutes.
- **Test shard is not blind.** Constants (the gain-weighted zero-DM filter, the integer negative rule, dropping
  the no-filter "swept" test from the decision) were set while looking at the test shard and the pulsar controls,
  before any other target shard was run.
- **Only 2048 channels** (750 MHz) of each band are searched, so all shards share one FDMT size.
- **Per-node files are excluded**; 68 table rows have no spliced 0001 file (`results/scans_missing.txt`).
- **Scan table in the pipeline.** `scans.csv` (1.5 MB) must be in the pipeline (`include`), because the 2 MiB plan
  answer cannot carry 17,839 shard specs; plan shards carry keys only.
- **Unvetted shard 0001 types.** Spliced files come in several node layouts (4-node 2-bit L, 8-node L/S); headers
  of eight layouts were checked, and two layouts were run end to end.
