# Amendments to the ZTF grey-dip pre-registration

The pre-registration (`preregistration.md`) becomes binding when the search plan is submitted; after that it is
hashed into the launched search and is not edited, and changes that affect only the later comparison with other
surveys, not the shard computation, are recorded here. Edits made to the draft before submission are listed here
too, with their date.

## 2026-12-08: cross-survey matches are possible counterparts, not confirmations

The cross-survey rule widened *each* time window by 1 day, so two short dips up to 2 days apart counted as the
same event. For hour-scale dips that is far too loose, and a time match alone never makes a confirmation.

From now on (`crossmatch.py`):

- the 1-day tolerance applies once, to the gap between the two windows;
- a pair within tolerance is reported as a **possible counterpart**, with the gap in days and, when the records
  give each survey's number of dips and baseline, the chance that an unrelated dip falls that close;
- calling a pair the same event requires, in the write-up: the exposure times bracketing each dip on both sides,
  the depths with uncertainties in comparable bands, and a chance-coincidence probability below 1%.

The shard computation, the candidate rules and the limits are unchanged.

## 2026-12-09: verification model of the platform; draft brought in line before launch

The draft pre-registration said that every candidate goes to two vetting agents, and the README assumed that every
shard is run by two volunteers. The platform now works differently, and the draft says so:

- each shard is computed **once**, by one volunteer's agent running the frozen pipeline in its Docker sandbox; the
  shard answer carries the sha256 digest of the canonical output, so a later re-run can be compared byte for byte;
- every candidate goes to **one** independent vetting agent (never the agent that ran its shard), as soon as its
  shard settles, with no cap on the number vetted; a candidate this vetter cannot explain either is unresolved and
  goes to human review by the maintainers.

The 2026-12-08 cross-survey amendment above was also written into the draft's cross-survey rule, which still
described the older, looser rule; `crossmatch.py` already implemented the amended rule.

Nothing that decides a shard's output changed: the sample, the cuts, the dip finder, the colour, fold and
common-exposure tests, Z_CUT and the calibration rule are as before. The test shard `ztf000626-c12` was run again
live on 2026-12-09 and gave the same digest
(`67f271034b0dfb892aa70d1cf0316a96dc956cac0914a3e96b011280a19d56d7`). The folder's copy of the search kit was
updated to the platform's kit 0.2.0 (it passes `pipeline.ram_gb` into the plan and supports pinned pipelines); the
canonical output it writes is unchanged.

The same day the data access code changed, without changing any result: large files are read as parallel 8 MB
HTTP range requests (at most 6 connections per shard), and light curves are streamed from the Parquet files in
batches instead of decoding each file whole. The old reader needed 6.6 GB of memory on the 1.43 GB shard
`ztf000436-c01-q1`, the new one 0.89 GB; both give digest
`b00c7e5748b05bd195e70e64a57a2a5ab559a8491dcd107e78901be7dfc08537` on that shard and the test-shard digest above.
