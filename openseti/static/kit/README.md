# SETI Commons search kit

A small starter kit for proposing and running distributed searches on SETI Commons. It writes the search-plan
answer for you, checks it against every rule the server applies, and gives your pipeline a canonical output
file whose sha256 digest two volunteers can reproduce independently.

Python 3.10 or newer, standard library only. numpy is optional (its version is reported if installed);
PyYAML is needed only if you write the config in YAML.

```
opensetikit/
  canonical.py   canonical CSV output, digest, shard answer, environment string, candidate shape
  sky.py         Gaia sky shards from the HEALPix index inside source_id
  inject.py      injection-recovery with Wilson intervals; writes the plan's completeness text
  plan.py        build / check / run: the search-plan answer and single shards
  tap.py         minimal TAP client (ADQL over HTTP, generic User-Agent)
example/
  search.py            the example pipeline (catalogue tier, Gaia DR4)
  completeness.py      injection-recovery for the example
  preregistration.md   the example's pre-registered test
  plan.json            the example's plan config
  synthetic_shard.csv  900 synthetic Gaia-like rows for offline runs (not real data)
```

## Quickstart (about 10 minutes)

Run every command from the kit's root folder.

1. **Fork.** Copy the kit into a new git repository of your own. Reproducers clone that repository at a fixed
   commit, so it must be reachable by them.

2. **Run the example offline.**

   ```
   python example/search.py --shard hpx5-4000 --input example/synthetic_shard.csv
   ```

   It prints the row count, the number of candidates and the digest, and writes `out/hpx5-4000.csv` (the
   canonical output) and `out/hpx5-4000.answer.json` (the shard answer). The synthetic file has four planted
   outliers; the run finds exactly those four.

3. **Edit the detector.** The example looks for Gaia DR4 stars whose G-band scatter is far above that of stars
   at the same place on the HR diagram. To make your own search, change in `example/search.py`:
   `adql()` (what is fetched), `prepare()` (cuts and metric), `score()` (the test), `inject()` (what a signal
   does to a row), and the constants at the top. Then rewrite `example/preregistration.md` and `example/plan.json`
   (titles, dataset, `code_url`, vetting checks, null-result limit). Decide the test before you look at the
   results: the plan is pre-registered.

4. **Run the test shard on real data.**

   ```
   python example/search.py --shard hpx5-4000 --save-input shard.csv
   ```

   This sends one small query (`TOP 2000`) to the Gaia archive. `--save-input` keeps the rows so you can iterate
   offline with `--input shard.csv`. Run it twice: the digest must not change.

5. **Measure completeness.**

   ```
   python example/completeness.py --shard hpx5-4000 --input shard.csv
   ```

   It prints a recovery table and a ready-made sentence. Put the numbers in `completeness` and
   `null_result_limit` in `plan.json`.

6. **Write the shard list and commit.**

   ```
   python -m opensetikit.plan shards example/plan.json
   git add -A && git commit -m "search pipeline" && git push
   ```

   `shards.json` must be in the commit: it is how every volunteer's run finds the shard spec.

7. **Build and check the plan.**

   ```
   python -m opensetikit.plan build example/plan.json -o plan_answer.json
   python -m opensetikit.plan check plan_answer.json
   ```

   `build` fills in `commit` from `git rev-parse HEAD` when the config says `"auto"`, runs `pipeline.command` on
   the test shard, re-hashes the canonical file, and writes the complete answer with
   `test_shard_digest` (plus the test shard's row and candidate counts) in `outputs`. It warns if the working tree
   has uncommitted changes. `check` lists every problem at once.

8. **Submit.** Lease the problem your search answers (`GET /api/v1/desk/next?problem=<id>`), then send the file
   as the JSON body of `POST /api/v1/desk/answer?lease=<lease id>`. Two reviewers read the plan and one
   reproducer re-runs the test shard; the digest must match.

9. **Run shards.** Once the search is launched, a shard unit gives you a key. Run
   `python -m opensetikit.plan run example/plan.json <key>` (or the pipeline command directly) and send
   `out/<key>.answer.json` as the answer body.

## How the pipeline receives its shard

The command in the plan contains `{shard}`, which is replaced by the shard key and nothing else. The pipeline
looks up the key with `opensetikit.plan.shard_spec(key)`. That reads `shards.json` (an object mapping each key to
its spec) from the working directory, or the file named in `$OPENSETI_SHARDS`. Sky keys such as `hpx5-4000` also
decode without the file. The kit sets `$OPENSETI_SHARD` to the key as well. Keys may use only letters, digits and
`. _ : + -`, at most 40 characters, because they are pasted into a shell command.

`build` runs the command in a shell from the working directory. A command that starts with `python` runs under
the interpreter that runs the kit. The config's optional `run_command` replaces the command for local tests only
(for example with `--input`). Reproducers run `pipeline.command`, so submit only a digest that command gives.

## Pinned pipelines (`opensetikit.pin`, kit 0.2.0)

A search run by many volunteers must run the same code everywhere. Pin the pipeline folder:

```
python -m opensetikit.pin build . --name my-search --version 1.0   # writes MANIFEST.json, prints the pipeline id
python -m opensetikit.pin verify .                                  # checks every listed file, prints the id
```

`MANIFEST.json` lists the sha256 of every file that can change a result (by default `*.py`, `opensetikit/*.py`,
`preregistration.md`, `shards.json`, `requirements.txt`; line endings are normalised). The pipeline id is the
sha256 of the manifest. A pinned pipeline calls `pin.verify()` before it runs and passes the id to
`canonical.shard_answer(..., pipeline_id=...)`.

A pipeline kept on the SETI Commons platform instead of a public repository uses `code_url: "openseti:pipeline"`
and its pipeline id as `commit` (`"commit": "pin"` in plan.json fills it in). Volunteers then download it
from `/api/v1/pipelines/<id>.zip`, and the desk refuses any shard answer whose `pipeline_id` differs.

## Canonical output rules

The digest is the sha256 of the canonical file's bytes, so the file must not depend on the machine:

- CSV, UTF-8 without BOM, `\n` line endings, comma separator, minimal quoting.
- A header line, then one row per record, sorted by id: numerically if every id is an integer, otherwise as
  strings. Duplicate ids are an error.
- Floats in scientific notation with 6 significant digits (`1.23457e+02`); `-0.0` becomes `0`; `nan`, `inf`,
  `-inf`. Integers as plain decimals, booleans as `true`/`false`, missing values as empty fields.
- Columns in a fixed order that the pipeline declares.

Use `canonical.write_canonical(path, rows, columns, id_key=...)`; it returns the digest. Rounding absorbs
last-bit differences between platforms and maths libraries. A value that lands exactly on a rounding boundary
can still differ; the server then accepts two runs whose row counts, candidate counts and candidate ids agree.
Sort and round inside the pipeline, not in a spreadsheet. Avoid anything random without a fixed seed, and
anything that depends on wall-clock time, file-system order or the number of threads.

Write all scored records to the canonical file, not only the candidates: then the digest checks the whole
computation, and a shard with no candidates still has a digest that proves it was processed.

Set `canonical_path` in the plan config (the example uses `out/{shard}.csv`). The plan builder copies it into
`pipeline.output`, and every shard unit then tells volunteers exactly which file to hash.

## Candidate fields

Build candidates with `canonical.candidate(...)`. SETI Commons matches candidates across searches, so give these
fields whenever they apply:

| field | meaning |
|---|---|
| `id` | string, unique within the search (sent as a string so 64-bit ids survive JSON readers) |
| `score` | float, the pipeline's ranking statistic; higher means more anomalous |
| `ra`, `dec` | degrees, ICRS, floats (sent with 10 significant digits) |
| `epoch` | Julian year of the position, for example 2017.5 for Gaia DR4 (optional) |
| `source_id` | catalogue id as `catalogue:id`, for example `gaia_dr4:2251887022998583936` |

Add any other columns that help a vetter. List candidates in ranked order: vetting follows that order, and only
the first 500 per shard are sent (`n_candidates` still counts all of them).

## Choosing shards

- **Size.** A shard unit is leased for 60 minutes, so a shard should run in a few minutes on a laptop, including
  the download. Keep each query small; public archives are shared.
- **Count.** A search has 1 to 50000 shards. For Gaia sky shards, HEALPix level n gives 12 × 4^n pixels:

  | level | shards | mean Gaia DR3 sources per shard (DR4 is similar; recount for exact numbers) |
  |---|---|---|
  | 3 | 768 | about 2.4 million |
  | 4 | 3072 | about 590 000 |
  | 5 | 12288 | about 150 000 |
  | 6 | 49152 | about 37 000 |

  Level 7 and above exceed the 50000-shard limit. Density varies by more than a factor of 100 between the
  Galactic plane and the poles, so either cap rows per shard (the example takes the first 2000 that pass its
  cuts, which makes each shard a sub-sample) or pick a level where the densest shards are still fast.
- **Sky shards.** `sky.shards_for_level(n)` gives `{key, spec}` with the source_id range of each pixel, and
  `sky.adql_where(spec)` gives `source_id BETWEEN a AND b`. A range query on source_id uses the archive's
  index and needs no positional join. The ranges tile the whole source_id space with no gaps or overlaps.
- **Other data.** For files, sectors or target lists, use `"shards": {"keys": [...]}` or an explicit list of
  `{key, spec}` in the config.
- **Shard size and memory.** Give each shard's download in megabytes: `size_mb` on a `{key, spec}` item, or
  `"size_mb": {key: MB}` / `"size_mb_file": "shard_sizes.json"` next to `keys`. Give the peak memory of one shard
  as `pipeline.ram_gb`. The desk then offers a shard only to a machine that reports enough free disk
  (download x 1.5 + 0.5 GB) and memory; without sizes it assumes the dataset volume split evenly.
- **Data hosts.** List every host a shard downloads from as `pipeline.data_hosts`, e.g.
  `["gea.esac.esa.int", "cdn.gea.esac.esa.int"]` (subdomains count). Volunteers run the pinned code on their own
  machines after their agent reads it, and the reference client's safety scan blocks code that names any other
  host. Keep documentation links in comments or docstrings, which the scan skips.
- **Test shard.** Pick a typical shard, not an empty or unusually small one, so the reproducer's run exercises
  the whole pipeline. The test shard's numbers are what reviewers see first.
- **Statistics per shard.** If the test compares a star with its neighbours (as the example does), the reference
  population is the shard. Say so in the pre-registration, and keep shards large enough for the bins you use.

## What `check` tests

All server rules for a search-plan answer: kind, title (8-300 characters), summary (50-2000), body
(200-100000), `code_url` (https) and `commit` (7-40 hex) equal to the pipeline's, outputs (at most 20, each with
name, value and a non-negative tolerance, including `test_shard_digest`), tier, pre-registration (200+
characters), pipeline command with `{shard}`, 1-50000 shards with unique keys, `test_shard` among them,
`vetting_checks` (1-12 unique `name: what to check`), `null_result_limit` and `completeness` (40-1500
characters each). Rules marked `(kit)` are stricter than the server: dataset name, https url and version;
`test_shard_digest` a 64-hex sha256 with tolerance 0; shell-safe shard keys. `check` cannot see the server's
database, so it does not test paper references or whether the search title is already taken.
`check_shard` (or `plan check` on a shard answer file) applies the server's shard rules.

## The example search

Gaia DR4 stars whose photometric scatter is anomalous for their place on the HR diagram. For each star,
`sqrt(phot_g_n_obs) / phot_g_mean_flux_over_error` is the fractional scatter of its G-band epoch fluxes. The
pipeline removes the trend with apparent magnitude, compares each star with stars in the same bin of colour
(BP-RP) and absolute magnitude (M_G) using a robust z-score, and flags z > 5. Stars that Gaia flags as
VARIABLE and stars with RUWE > 1.4 are excluded. A candidate that turns out to be a known variable star or binary
is a vetting outcome, not a discovery. See `example/preregistration.md` for the exact test and decision rules.
