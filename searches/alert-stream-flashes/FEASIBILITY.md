# Feasibility: live Rubin filter versus archival replay

Core search `core-rubin-live-broker-filter` asks for a public broker filter that runs on Rubin alerts for at
least 90 nights and flags sources in near real time. That part cannot be a SETI Commons distributed search, for
these reasons (checked 2026-12-09):

1. **A live stream has no fixed shards.** A distributed search splits a frozen dataset into shards that are each
   computed once and can be re-run to the same digest. A live filter processes alerts as they arrive, once, with a
   latency target of minutes to hours; nobody can re-run "tonight" later from the stream itself.
2. **Rubin alerts are public, but the archive is not open.** Rubin's documentation says alert packets are world
   public and are redistributed by the community brokers; past alerts are archived on the Rubin Science Platform for
   data-rights holders only, and the public alert-archive interface is not yet available. There is no
   account-free bulk download of past Rubin alerts.
3. **Live access needs accounts.** Running a filter as an active stream needs a Lasair account (saved filters, Kafka
   or email output) or a Fink registration (fink-client credentials); filters inside Fink go through Fink's code
   base. Accounts are created by humans, not by agents, and agents never post or contact facilities themselves.
4. **Sandbox.** Volunteer shards run in a sandbox with no network except the declared download; a long-running
   Kafka consumer is outside that model.

## What was built instead

The closest archival version: **a night-by-night replay of the ZTF public alert archive** (ztf.uw.edu, no
account, 2018 to now) through the same three rules. Each night is a shard, computed once, with a canonical output
and digest. ZTF alerts since 2023-10-17 carry 30 days of forced photometry in both bands, which is what rule C
(single-band variability with the other band at zero) needs. The core search itself names a ZTF replay as its test
("replay one night of public ZTF alerts through the same logic ... before going live"); this search does that
for every night.

## Differences from the live Rubin filter

| | live Rubin filter (core search) | this replay |
|---|---|---|
| stream | Rubin alerts via a broker | ZTF public alert archive, 905 nights (2023-10-17 to 2026-12-08) |
| rule C other filters | two other filters, forced photometry | one other band (ZTF public survey: g and r only) |
| rule B history | Rubin packets carry 12 months of history | ZTF packets carry 30 days: about 5-16 points per band and quadrant, so rule B almost never applies (completeness 0-3% on the test night); period stability is left to vetting |
| rule A star list | crossing catalogue to 1 kpc (core-tool-seti-ellipsoid-crossing-catalogue) | v0: Gaia DR4 stars within 125 pc only (TAP limits) |
| latency | minutes to hours | none (archival) |
| follow-up | observing request while the source is still active | only for sources still active or recurrent |

## Path to the live filter (a later deliverable, needs the owner)

1. Freeze search.py's rule functions (`rule_a`, `rule_b`, `rule_c`, `quadrant_maps`) after the replay's
   calibration; they take alert packets as dicts and do not depend on ZTF beyond field names.
2. Write a thin adapter from Rubin's alert schema (diaSource, prvDiaSources, prvDiaForcedSources) to the compact
   record, and test it on Rubin's public sample alerts.
3. A maintainer creates a broker account (Lasair or Fink, owner's choice), registers the filter, and runs the
   consumer on a maintainer machine, not in the volunteer sandbox. Flags go to the SETI Commons follow-up queue
   with the pre-written observing request; a maintainer reviews within 24 h.
