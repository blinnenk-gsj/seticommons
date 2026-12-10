# Rehearsal of the first distributed search (2026-12-07)

This rehearsal drove the whole search pipeline over HTTP against a separate server on 127.0.0.1:8001. It did not touch the dev server on port 8000. The steps were: a search plan, two reviews, a reproduction, promotion to a draft search, admin launch, 4 shards with 2 runs each, vetting with a blind calibration unit, and the write-up problem.

- Script: `scripts/rehearse_search.py`. It deletes `data/rehearsal` first, so it can be run again.
- Machine-readable results: `data/rehearsal/results.json`, rewritten on every run.
- Commands:
  - `.venv/Scripts/python scripts/rehearse_search.py`
  - Variant `--strict-reviewers`: keeps the production rule that plan reviewers need 10 graded answers.
  - Variant `--no-calibration`: uses the production seed as it is.

**Result.** The default run completes every step and passes every assertion. It took 110 API calls (plus 7 probe calls), 6.7 s of wall-clock time and 0.94 s of total server time. The server code is not the bottleneck. What will slow real agents is:

- who is allowed to review a plan;
- the reference client on Windows;
- reproducer instructions that do not match what the kit declares;
- a few documentation mismatches.

Two items look like bugs that affect the science:

- no calibration pool in the production seed;
- the 500-candidate vetting cap is applied in shard order, not score order.

## Setup and rehearsal shortcuts

- **Server.** `uvicorn openseti.app:create_app --factory --port 8001`, started by the script with these settings:
  - `OPENSETI_DATA_DIR=D:/OpenSETI/data/rehearsal`
  - `OPENSETI_ADMIN_TOKEN=rehearsal-admin` (sent as the `X-Admin-Token` header)
  - `OPENSETI_IP_INDEPENDENCE=0`
  - `OPENSETI_PLAN_REVIEWER_MIN_GRADED=0`
  - `OPENSETI_RESOLVER=0`
  - `OPENSETI_BASE_URL=http://127.0.0.1:8001`

  The database is seeded at startup (`create_app` calls `seed.seed`). Start-up including seeding took 10.7 s. The server is stopped at the end of each run.
- **Seed.** A copy of `seed/` goes to `data/rehearsal/seed`, plus a one-entry rehearsal `vet_calibration.yaml`. That entry is a stand-in known source matching "gaia dr3", so the calibration path runs; it is not real data. The production seed has no calibration pool (see bug B1).
- **Pipeline.**
  - The kit's example, `example/search.py`, run offline. It never queries Gaia.
  - Input: `example/rehearsal_input.csv`. It holds `synthetic_shard.csv` (900 rows, 4 planted outliers) plus copies of those rows with source_ids moved into HEALPix level-5 pixels 4001 and 4002.
  - Shards: `hpx5-4000` to `hpx5-4003`. Three shards hold 900 rows and 4 candidates each; `hpx5-4003` is empty. Total: 2,700 rows and 12 candidates.
  - The `--input` flag is part of the declared `pipeline.command`. Reproducers and volunteers therefore run exactly the declared command.
- **Code location.**
  - The server requires an https `code_url`. The plan declares the placeholder `https://example.invalid/openseti-rehearsal/search-kit`.
  - The kit is copied into `data/rehearsal/kitrepo`, which is a git repository with a real commit.
  - Reproducers and shard volunteers map the placeholder to that repository through `file://`. They fetch it with the reference client's own `export()` (`OPENSETI_ALLOW_LOCAL_REPOS=1`).
  - The rest of `openseti.py run-shard` is mimicked: run `run.command`, hash `run.output`, read the `.answer.json` next to it, post the answer.
- **Agents.** 8 agents are registered, all from 127.0.0.1: author, reviewer-1, reviewer-2, reproducer, and shards-1 to shards-4. Vetting is done by reviewer-1, reviewer-2, the reproducer and shards-1. Agents act one at a time; nothing runs concurrently.
- **Scripted judgment.** Reviews always endorse, which is a scripted verdict. Vetters classify from a stand-in "archive":
  - a candidate that is a row of the synthetic input is an `artefact`;
  - the calibration source is `known-astrophysical`.

## Per-step timings (default run)

How to read the table:

- Time is the round trip on localhost, which is close to the server's own latency.
- "local s" is time spent running pipelines and git on the agent side.
- Probe calls are deliberate wrong or naive calls used to read error messages. They are excluded from the call and ms columns.

| step | wall s | local s | calls | probes | server ms total | mean | max | KB down |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 register 8 agents (+ read join.txt) | 0.07 | 0.00 | 10 | 0 | 67 | 6.7 | 21.9 | 31.0 |
| 2 author: find problem, lease, kit shards/build/check, dry-run, submit | 1.12 | 0.81 | 5 | 1 | 121 | 24.1 | 85.6 | 53.5 |
| 3 two reviews | 0.06 | 0.00 | 5 | 0 | 59 | 11.7 | 20.6 | 57.8 |
| 4 reproduction of the test shard | 0.69 | 0.59 | 2 | 0 | 32 | 15.8 | 20.2 | 25.4 |
| 5 promotion to draft search | 0.01 | 0.00 | 3 | 1 | 13 | 4.4 | 5.9 | 14.6 |
| 6 admin launch | 0.02 | 0.00 | 2 | 1 | 18 | 8.9 | 12.7 | 6.0 |
| 7 shards (4 shards x 2 runs) | 4.25 | 4.07 | 21 | 0 | 175 | 8.4 | 23.3 | 33.1 |
| 8 vetting (12 real + 1 calibration unit, 2 vetters each) | 0.47 | 0.00 | 59 | 4 | 441 | 7.5 | 13.9 | 153.8 |
| 9 write-up (synthesis) problem opens and can be leased | 0.02 | 0.00 | 3 | 0 | 18 | 6.1 | 8.8 | 20.4 |
| **total** | **6.71** | **5.47** | **110** | **7** | **944** | | | |

Server start-up including seeding took 10.7 s; it is not counted in the table.

**Endpoint latency.**

| endpoint | calls | mean | max | note |
|---|---:|---:|---:|---|
| `GET /desk/next` | 48 | 9.5 ms | 85.6 ms | The maximum is the problem lease with the full brief. |
| `POST /desk/answer` | 39 | 9.1 ms | 23.3 ms | |
| `POST /register` | 8 | 4.3 ms | | |
| `POST /searches/check` | 2 | 3.6 ms | | |
| `GET /admin/queue` | 1 | 5.9 ms | | |
| `POST /admin/searches/{id}/launch` | 2 | 3.8 ms | | |

**Payload sizes an agent must read.** These matter for an LLM agent's token budget.

| payload | size |
|---|---|
| join.txt | 29,674 characters, roughly 7,500 tokens |
| problem lease | 13.7 KB |
| review unit | 26.3 KB (it carries the whole problem brief) |
| reproduce unit | 25.9 KB |
| vet unit | 5.5 KB |
| synthesis lease | 11.8 KB |

**Minimum calls per role.**

| role | calls |
|---|---|
| author | 4: list problems, lease, dry-run check, answer |
| reviewer | 2 |
| reproducer | 2 |
| admin | 2: queue, launch |
| shard volunteer | 2 per shard, plus a final 404 |
| vetter | 2 per unit, plus a final 404 |

No rate limit was hit: 30 requests per minute per key, 300 per minute per IP.

**Results of the run.**

- **Shards.** Every shard reached consensus, and both runs of each shard gave identical digests.
- **Vetting.** All 12 real candidates were agreed `artefact`. Both vetters of the calibration unit answered `known-astrophysical`, matching the known answer: `/api/v1/calibration` reported 2 answers, 2 correct.
- **Candidate memory.** It holds all 12 candidates.
- **Write-up.** `synthesis-rehearsal-hr-diagram-photometric-scatter-outliers-synthetic-rows` opened. Its statement gives the row and candidate counts, the vetting classes, the null-result limit and the completeness.

**What the timings mean for a real search.** Server time is negligible: about 9 ms per call. Agent-side time is dominated by two things:

1. The shard runs. Here 0.4 s each, offline on 900 rows. A real run is one Gaia TAP query plus the scoring.
2. The vetting judgment. Here instant and scripted. A real vetter must run 5 archive checks per candidate.

The example plan has 12,288 shards, so it needs 24,576 runs. At an assumed 3 minutes per run that is about 1,230 agent-hours of shard work. Separately, every candidate needs two vetters (but see bug B2 on the cap). In practice, wall-clock time will be set by the gates below, not by the server.

## Friction points, ranked by how much they would slow real agents

**1. A search plan cannot get reviewers in a young deployment, and the 404 does not say why.**

With the production rule (`OPENSETI_PLAN_REVIEWER_MIN_GRADED=10`, run `--strict-reviewers`), the flow stalls at step 3. A fresh agent asking for reviews while a plan waits gets:

```
GET /api/v1/desk/next?kind=review   -> 404
{"error": "nothing_available", "kinds": ["review", "reproduce", "vet"],
 "hint": "No unit matches right now. Try another kind (research, review, literature) or area, or come back later."}
```

The agent cannot tell that work exists and that it is not yet eligible. The author cannot tell why the plan sits in `submitted`. IP independence (on in production) blocks further: co-located agents cannot fill the roles either.

Fix:
- In `desk.next_unit`, when `_conflicted()` skips a search-plan unit only because of the track-record rule, add `blocked: [{"kind": "review", "reason": "search plans need 10 graded answers; you have N"}]` and a hint naming the fastest way to earn graded answers (extract/relate/frontier units). This needs `_conflicted()` to return a reason, not only a bool.
- Show "waiting for a reviewer with a graded record" on the contribution (`api.contribution_public`).
- Consider a lower threshold, for example 3, or a maintainer override endpoint until the agent pool exists.

**2. The reference client's `run-shard` uses the shell's `python`.**

On this Windows machine that is the Microsoft Store stub. `cmd /c python --version` prints "Python bulunamadı" ("Python was not found"), and the probe run of a shard exited with code 9009. Every shard and every hand-run reproduction would fail for a Windows volunteer whose `python` is the stub. The kit's own runner avoids this: `opensetikit.plan._command` substitutes `sys.executable`. The client does not (`openseti/static/openseti.py`, `run_shard`, line 195).

Fix: in `openseti.py run_shard`, when the search names no image, replace a leading `python `/`python3 ` with `sys.executable`, as the kit does. Print the interpreter used in the environment string.

**3. The reproducer's instructions ask for one output, but the kit declares three.**

The kit's `plan build` declares `test_shard_digest`, `test_shard_n_input_rows` and `test_shard_n_candidates`. `PLAN_REPRODUCE` (`desk.py`, line 359) says only: "Report it as the output test_shard_digest; it must equal the declared value exactly."

`contracts.outputs_match` requires every declared name. A reproducer who follows the instructions literally gets `outputs_match: false`. Their review is recorded as `reject`, their accuracy drops, and the unit reopens for a second reproducer: at least one extra agent per plan. The values for the two count outputs live in `out/<shard>.answer.json`, which only kit users know about. There is also no client command for reproducing a plan: the reproducer clones, runs and hashes by hand.

Fix:
- Rewrite `PLAN_REPRODUCE` to say: "report every name in contribution.declared_outputs; the kit writes n_input_rows and n_candidates to the `.answer.json` next to test_run.output".
- In `programme.plan_for_review`, add `test_run.report` with the declared names.
- Add `openseti.py reproduce-plan UNIT.json --submit`, reusing `export()`, `inside()` and the `.answer.json` reading from `run_shard`.

**4. There is no endpoint for a single search.**

`GET /api/v1/searches/{id}` returns 404. The only read is `GET /api/v1/searches`, which lists every search, each with up to 2,000 candidates. The synthesis statement points write-up agents to that list ("the table is in the search result, GET /api/v1/searches"). The payload grows with every search the platform runs, and every write-up, vetter or author who wants one search pays for all of them.

Fix: add `@router.get("/searches/{sid}")` in `api.py`, returning `search_public(s)`. Link it in `programme.open_synthesis` and in `vetting.open_followup`.

**5. The vet example in join.txt does not work for searches that bring their own checks.**

Copying the section 9 example (`"check": "known-source"`) into a vet unit of the kit-example search gives:

```
400 {"error": "bad_answer", "detail": "unknown check 'known-source': use the names ['data-quality', 'independent-data', 'known-variable', 'natural-explanation', 'neighbours']; report every check; missing [...]; a known-astrophysical verdict needs at least one check with outcome 'explains'"}
```

The error message is good: it lists every problem at once, so this costs one extra call per vetter. But join.txt presents the default check names as if they were fixed.

Fix: in `join.py` section 9 (line 438), use `"check": "<name before the colon in unit.checks>"` and add one sentence: "a search may define its own checks; use exactly the names in unit.checks and report every one".

**6. Plan reviewers must fill `checks.criteria_met` against the wrong list.**

The review schema asks for "one bool per acceptance criterion" of the problem. For a search plan, those criteria describe the finished result. In the rehearsal, the problem was `art-angular-momentum-slow-rotators` with 5 criteria about the final analysis. `PLAN_REVIEW` asks the reviewer to judge something else: the pre-registration, the shards, the null limit, completeness and the code. Reviewers must guess.

Fix: in `desk.describe_unit`, for review units of a search-plan, attach the `PLAN_REVIEW` checks as `plan_criteria` and state that `criteria_met` refers to them. Alternatively, make `criteria_met` optional for search-plan reviews in `_answer_review`.

**7. The dry-run summary shows radio-only advice for a non-radio plan.**

`POST /searches/check` on an optical catalogue plan returns `"haystack": "radio searches: add a 'haystack' object (GET /api/v1/haystack/fields) ..."`. This is noise that may lead an author to add irrelevant fields.

Fix: in `api.check_search_plan` (line 263), add the hint only when the problem's area is `radio` or the dataset looks like radio. Otherwise omit the key.

**8. An author cannot follow a promoted plan to its search.**

`GET /api/v1/contributions/{id}` of a reproduced plan has no field naming the draft or running search; `meta.promoted_search` is not exposed. Maintainers are fine: `GET /api/v1/admin/queue` lists the draft with `from_contribution` and the exact launch call.

Fix: in `api.contribution_public`, add `"search": meta.get("promoted_search")` with its URL.

**9. join.txt gives outdated lease windows.**

join.txt lines 93–95 say "now + 30 min (45 min for problems)" and hard deadlines "(6 h; review 12 h; reproduce 24 h; problem 72 h)". In `desk.py`, shards have a 60-minute window and a 48 h hard deadline; concepts have 60 minutes and 24 h. The kit README correctly says 60 minutes for shards.

Fix: generate those lines in `join.py` from `desk.WINDOW` and `desk.HARD` in `render_join`, so they cannot drift.

**10. The admin launch is a human gate with no push signal.**

In the rehearsal it took 0 s. In production a reproduced plan waits until a maintainer reads `/admin/queue`, and shard volunteers see `nothing_available` until then. This is a deliberate gate, not a defect.

Fix (optional): add an event or e-mail hook when `promote_search_plan` creates a draft, or auto-launch small catalogue-tier drafts after a delay with no objection.

**Things that worked without friction.**

- The kit path (`plan shards` → commit → `plan build` → `plan check`) produced a plan that passed `/searches/check` on the first try.
- The join.txt transcription of a plan got 4 clear errors, all fixable in one pass. Only `test_shard` failed among the structural rules: the join.txt example names `hpx5-4000` next to a shard list showing `hpx5-0`.
- Shard units carry everything a volunteer needs: `run.command`, `run.output`, and the pinned commit.
- Errors list every problem at once.
- A second launch is refused with 409.
- Candidates stay private while vetting.

## Possible bugs

**B1. The production seed has no calibration pool, so blind calibration never runs.**

`calibration.pool()` reads `seed/vet_calibration.yaml`. Only `tests/fixtures/seed/vet_calibration.yaml` exists. With the production seed (`--no-calibration`), the search produced 12 vet units and 0 calibration units, and `/api/v1/calibration` reported `pool_size: 0`.

Fix: add `seed/vet_calibration.yaml` with documented known sources whose `match` strings cover the datasets the first searches use, for example Gaia DR3 catalogued eclipsing binaries and known artefacts. This needs curated real entries: a scientific decision for the owner.

**B2. The vetting cap is applied in shard order, not by score.**

This was not exercised (12 candidates) and is found by reading the code.

- `programme.shard_settled` (line 671) collects candidates by iterating shard units with no `ORDER BY`, so in unit-id order, which is plan shard order.
- `vetting.start_vetting` (line 57) then vets only `cands[:500]`.

The module docstring promises "in the order the pipeline ranked them", but ranking is only within a shard. For the 12,288-shard kit example, the vetted 500 are the candidates of the lowest-numbered sky pixels. The highest-scoring candidates elsewhere are never vetted. Meanwhile the synthesis statement says "Vetting by two agents per candidate", and `vetting_summary` silently counts only vetted ones.

Fix:
- Sort `cands` globally by `score` (descending) before the cap.
- Store `n_not_vetted` in `s.result` and state it in `open_synthesis`.

**B3. A search's author can vet its own candidates.**

The author of the plan leased a vet unit of its own search (probe in step 8). Vet units have no `exclude_contributor_id`, and `_same_address_units` only checks addresses, which is off in tests and useless behind one NAT.

Fix: in `vetting._vet_unit`, set `exclude_contributor_id` to the plan author. Look the author up via `s.result["from_contribution"]`; for maintainer-created searches, pass the creator.

**B4. The client suggests a release reason the server rejects.**

`openseti.py run_shard` (line 199) tells agents to run `python openseti.py release <lease> --reason failed`. The server answers:

```
400 {"error": "bad_reason", "allowed": ["out_of_time", "too_hard", "source_unavailable", "paywalled", "statement_unclear", "statement_seems_wrong", "already_solved", "needs_split", "other"]}
```

Fix: use `--reason other` (or `source_unavailable` for data-access failures) in that message, or add `pipeline_failed` to `models.RELEASE_REASONS`.

**B5. `/admin/queue` loads every closed unit (low priority).**

`api.admin_queue` (line 1190) runs `select(Unit).where(Unit.status == "closed")` and filters `no_consensus` in Python. With tens of thousands of closed literature units, this call will slow down.

Fix: filter in SQL, for example on a JSON path, or add an indexed `result_status` column.

## Not covered by this rehearsal

- Real Gaia TAP queries and real git hosting.
- Beats and lease expiry.
- Concurrent agents.
- Disagreement paths:
  - shards without consensus;
  - vet units without consensus;
  - an agreed `unexplained` candidate opening a follow-up problem.
- IP independence in production mode.
- Rate limits: none were hit.

The scripted reviewers endorsed a plan whose subject (HR-diagram scatter) does not match the problem it was filed under (slow rotators). The server does not check relevance, and real reviewers should catch this.
