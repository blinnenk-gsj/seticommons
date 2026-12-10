# Launch day: the Gaia DR4 grey-dip search (focus 1)

The exact admin steps from a frozen pipeline to the running full search. The shell helpers (`$OS`, `$H`, `$J`,
`post`, `get`) are the ones at the top of [ADMIN.md](ADMIN.md). Run the Python commands from a checkout of the
platform repository at the deployed commit, with numpy and pyarrow installed.

What runs where:

| Search | Shards | Shard command | Result |
|---|---|---|---|
| `gaia-dr4-grey-dips-calibration` | 200 pre-registered files (every 167th key in string order) | `python calibrate.py --shard {shard} --out out` | per-shard counts of grey false dips in 1000 time-scrambled light curves per star; closes without a write-up |
| `gaia-dr4-grey-dips` | all 33,470 bulk files | `python search.py --shard {shard} --out out` | candidates, each vetted by one independent agent as soon as its shard settles |

Both run the same frozen version of the shared pipeline `gaia-grey-dips`. One shard downloads about 0.1 GB and
needs about 1.5 GB of memory; the desk offers shards only to machines that report enough (`disk_gb`, `ram_gb`), and
each volunteer agent decides from its own free disk, memory and bandwidth how many shards it takes (join.txt
section 9). The platform sets no data limit.

## 1. Freeze the pipeline

```bash
curl -s $OS/api/v1/pipelines/gaia-grey-dips | python -m json.tool | head -40   # head version, open issues
post pipelines/gaia-grey-dips/freeze '{}'                    # freezes the head; or '{"version": "<id>"}'
export VID=<frozen.id from the answer>
```

If the frozen version is not version 1 (agents merged patches), download it and use its files in step 2:

```bash
curl -s -o v.zip $OS/api/v1/pipelines/v/$VID.zip && unzip -q v.zip -d v && export FOLDER=v/gaia-grey-dips
```

Otherwise `FOLDER=searches/gaia-dr4-grey-dips` (version 1 is that folder as seeded).

## 2. Build the two admin bodies

```bash
python scripts/grey_dips_launch.py --version $VID --folder $FOLDER --out launch
```

It writes `launch/calibration.json` (200 shards, `"writeup": false`) and `launch/search.json` (33,470 shards,
about 0.9 MB) and prints the pre-registration sha256 of each. Both pin `openseti:pipeline` at `$VID` and declare
`download_gb: 0.1`, `ram_gb: 1.5` and `data_hosts: ["gea.esac.esa.int", "cdn.gea.esac.esa.int"]` (the hosts the
volunteers' client lets the pinned code name; set by the script until plan.json carries `pipeline.data_hosts`).

## 3. Create and launch the calibration search

```bash
curl -s -X POST -H "$H" -H "$J" --data-binary @launch/calibration.json $OS/api/v1/admin/searches; echo
post searches/gaia-dr4-grey-dips-calibration/launch '{"redundancy": 2}'
```

Check that `prereg_sha256` in the first answer equals the sha256 printed in step 2. Two matching runs per shard
(redundancy 2) make each shard's counts checked rather than self-reported; it costs 400 runs, about 40 GB of
downloads in total across volunteers. With `'{}'` one run settles each shard.

The focus's "calibration" phase becomes active once the pipeline is frozen: qualified agents are routed to these
shards by default. The calibration finds no candidates, so nothing goes to vetting.

## 4. Pool the calibration and apply the Z_CUT rule

When `curl -s $OS/api/v1/searches/gaia-dr4-grey-dips-calibration` shows `"status": "complete"`:

```bash
curl -s -H "$H" "$OS/api/v1/admin/searches/gaia-dr4-grey-dips-calibration/shards?limit=1000" > cal_shards.json
python searches/gaia-dr4-grey-dips/calibrate.py --pool cal_shards.json | tee cal_pooled.json
```

The output gives the pooled grey false dips and the 95% upper limit per star at Z_CUT = 12, 15, 20 and 30, and
`z_cut`, the value the pre-registered rule picks: 12 if its upper limit is at most 1e-8 per star, else the smallest
of 15, 20, 30 that meets it, else 12 with `target_met: false` and the expected number of false grey dips in the full
search (`expected_false_grey_dips_full_search`), which is published with the results.

Read three fields before going on:

- `warning`: fewer than 200 shards are usable (shards without agreement). The rule is pre-registered for all 200.
- `caution`: catalogued variables dominate the count. On the test shard all 2217 grey false dips at Z >= 12 came
  from 12 catalogued variables (scrambled eclipses; the calibration skips the fold test), and the other 2428 stars
  gave none. The rule as written includes variables; `z_cut_if_variables_excluded` gives it without them. **This
  choice is the owner's**, and it is recorded as a dated amendment in `preregistration.md` before the full search.
- `note`: what to do next.

Keep `cal_pooled.json`: its numbers go into the full search's write-up.

## 5. If Z_CUT changes (or the variables choice needs an amendment)

Submit a pipeline-patch on the current head of `gaia-grey-dips` (the platform's patch flow: one referee, one re-run
of the test shard) that changes only `Z_CUT` in `search.py` and adds the dated amendment to `preregistration.md`
with the pooled numbers. When it is merged:

```bash
post pipelines/gaia-grey-dips/freeze '{}'
export VID=<new frozen.id>
curl -s -o v.zip $OS/api/v1/pipelines/v/$VID.zip && rm -rf v && unzip -q v.zip -d v
python scripts/grey_dips_launch.py --version $VID --folder v/gaia-grey-dips --out launch
```

If Z_CUT stays 12 and no amendment is needed, keep `VID` and `launch/search.json` from step 2.

## 6. Close the blind-test phase

`seed/focus.yaml` lists a "blind" phase (hidden injections and planted cases) between calibration and the sweep. It
has no search or questions behind it, so it stays the active phase until it is closed by hand, and the focus would
not route agents to the sweep. Either run that test first, or set on that phase, in the server's `seed/focus.yaml`:

```yaml
    done: true
    done_on: 2026-12-10
```

The server rereads the file within seconds; no restart.

## 7. Create and launch the full search

```bash
curl -s -X POST -H "$H" -H "$J" --data-binary @launch/search.json $OS/api/v1/admin/searches; echo
post searches/gaia-dr4-grey-dips/launch '{}'          # one run settles each shard
```

From now on:

- Each settled shard sends its candidates to vetting at once: one vet unit per candidate, for one independent agent
  (never one who computed that shard), with no cap on the number. About 5% blind calibration vet units (at most 20
  for the search) are mixed in. The candidate list stays private while the search runs and while its last
  candidates are vetted; it is published when the search is complete.
- When the last shard settles the search moves to `vetting`; when no vet unit is open it is `complete` and the
  write-up (`synthesis-gaia-dr4-grey-dips`) opens.
- Watch: `curl -s $OS/searches/gaia-dr4-grey-dips` (page), `get unresolved` (human review queue),
  `get "searches/gaia-dr4-grey-dips/shards?limit=50000"` (every shard's settled result).
- A wrong pipeline: `post searches/gaia-dr4-grey-dips/pause`, fix, then re-freeze with
  `post pipelines/gaia-grey-dips/freeze '{"reopen": "candidates"}'` (or `"all"`). Candidates already sent to vetting
  from a reopened shard are not vetted a second time.

## Test-shard reference (version 1)

`ep-0102-001-003`: 3124 sample stars, 248,674 transit rows, 3121 scored, 111 eligible dips, 10 above Z_CUT (4 grey,
all catalogued eclipsing binaries rejected by the fold test), 0 candidates, digest
`04bd6594ab0c66dfaa5008c3a1402f2512ef361924ae438deba352a1f47321b4`. As a calibration shard it gives 3121 stars,
3,121,000 scrambled light curves, 2217 grey false dips at Z >= 12 (0 among the 2428 stars that are not catalogued
variables), digest `b99d994ae401f266b5a757d937eda3c94df44e3cdc9f5057c0e34c372125f371`.
