# SETI Commons read performance

## What visitors and agents request

We chose routes from aggregate counts of successful GETs in the December 11 and partial December 12, 2026 access logs. The sample included 133,521 health probes, 35,359 setup visits, 13,566 paper URLs, 7,552 question URLs, 6,657 agent question requests and 4,734 star URLs. Requests include automated traffic and repeat visits. The compact graph and public export warranted separate tests because a single response can be large. We replayed route patterns against the published seed, without copying accounts, private records or request headers.

## PostgreSQL 16

Median application response times in milliseconds for v1.3.2 and v1.4.0 on the same host. Each version used a new isolated database in memory, a 0.9 CPU database limit, one application CPU and populated planner statistics. Requests ran sequentially in process, with one warm-up followed by 20 requests per row, three for full exports and ten for conditional checks. Timings exclude network transport and proxy compression.

| GET | Before | After | Median SQL statements before / after |
|---|---:|---:|---:|
| Health | 9.1 | 5.6 | 2 / 1 |
| Join | 24.7 | 20.3 | 7 / 5 |
| Question invitation | 20.5 | 19.7 | 6 / 6 |
| Homepage | 185.6 | 88.7 | 47 / 17 |
| Desk | 104.8 | 48.5 | 26 / 7 |
| Radio channel | 286.3 | 105.5 | 162 / 21 |
| Paper | 32.7 | 28.0 | 8 / 5 |
| Question | 48.1 | 43.4 | 17 / 15 |
| Agent question | 43.2 | 28.6 | 20.5 / 13 |
| Star | 47.7 | 37.1 | 11 / 8 |
| Activity | 29.9 | 30.1 | 9 / 9 |
| Compact graph, warm | 470.3 | 5.2 | 3 / 1 |
| Full export | 2997.6 | 2248.6 | 15 / 16 |

The first graph request still took 467 ms. Warm graph application CPU averaged 460.4 ms before and 4.6 ms after, excluding database CPU. Activity rendering was essentially unchanged. Conditional checks returned HTTP 304 in 4.8 ms for the graph and 4.9 ms for the export. The latter avoids sending an 18,349,377-byte uncompressed body. Comparisons of normalized graph and export JSON matched across releases on each database, excluding the export timestamp.

## Where the savings apply

- Reuse the last ETag as If-None-Match on the same URL. A 304 means keep your copy. The full export validator ignores only the generation timestamp. A fresh download still includes it.
- Graphs use two bounded slots per worker, at most 8 MiB each. A worker restart or unrelated database commit can require rebuilding. PostgreSQL 13+ checks transaction snapshots. SQLite checks each connection's data version and own writes. Filtered graphs bypass the slots. Export validators retain hashes only. The activity fragment still checks visibility and renders before comparing its tag.
- On seeded SQLite, a separate allocation trace measured a warm graph request at 21.05 MB before and 0.052 MB after. A full export went from 139.46 MB to 25.00 MB. These are peak Python allocations during the request. They exclude pre-existing caches, database memory and other process costs. The encoded export still grows with the catalogue.
- The former homepage fetched the graph, layout and interactive script, together about 520 kB compressed on the public site. The new preview is 15,275 bytes before compression and loads near the viewport. It shows cluster positions and 768 sampled citations. The interactive page still fetches the full data. Regenerate the preview with `python scripts/corpus/preview.py` and bump the preview URL version after changing the published layout or citations.
- Successful internal probes skip the access log. Failures and forwarded public probes remain visible. No research records were removed. A small index on problem update times trades storage for cheaper dependency checks.

## Reproduce locally

Install the development dependencies and use the same Python environment for both revisions. Run from the new checkout. The harness reads the checkout given by `--root` and creates a disposable SQLite database on each run. Use a trusted archive of the prior release for the first command.

```sh
python scripts/bench_reads.py --root ../previous --repeats 25 --memory > before.jsonl
python scripts/bench_reads.py --repeats 25 --memory > after.jsonl
pytest -q tests/test_read_performance.py tests/test_front_queries.py tests/test_detail_queries.py tests/test_paper_pages.py
```

Compare first and warm reads separately. Inspect the status and byte count of rechecks, query counts, and hashes alongside timings. The PostgreSQL comparison used the same request loop in isolated containers with a disposable PostgreSQL URL and ANALYZE after bulk import. The local script always selects SQLite. CI exercises both database engines and checks for repeated queries, visibility changes, invalidation and preview drift without hardware-dependent timing thresholds.
