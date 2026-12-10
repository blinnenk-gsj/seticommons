# Pilot: does an agent add anything to the pipeline?

Written 2026-12-08. Before SETI Commons asks volunteers to spend model credits on vetting, measure what an agent adds.

## Case set

`searches/gaia-dr4-grey-dips/pilot_cases.py` builds 20 blinded cases from the real Gaia DR4 light curves of the
pilot shard ep-0102-001-003. Identities are removed (closed world: the answer must come from the data given,
because a planted dip is not in Gaia's own archive).

| type | n | right answer |
|---|---|---|
| real grey dip of a catalogued eclipsing binary | 4 | known-astrophysical (eclipse) |
| grey dip planted in a non-variable star | 6 | unexplained |
| grey dip planted in a catalogued variable | 6 | unexplained |
| reddened, dust-like dip planted in a non-variable star | 4 | known-astrophysical (dust-like) |

Agents receive `pilot/cases.json` and `pilot/cases/*.csv` only. The answer key `pilot/key.json` is git-ignored;
`pilot/KEY.sha256` fixes it before any agent answers.

## Arms and measures

1. **Pipeline alone**: the pipeline's own verdict, recorded in the key. Measured: 15 of 20 right.
2. **Pipeline plus agent**: an agent gets each case, the pipeline's output and the same five checks as the vet
   brief, and returns a verdict with evidence.

Measures per arm: right answers (with a 95% interval), planted dips dismissed, eclipses called unexplained, a
scientist's minutes to review each answer, and model cost per case. Run with at least two different models.
Decision: if the agent arm is not clearly better on the cases the pipeline gets wrong, agents vet only those
kinds of case and the rest are settled by the pipeline.

## First finding: the common-epoch test rejects real dips

Of the pipeline's 5 misses, 4 are the common-epoch test calling a planted dip an instrumental artefact (other
stars were low within 0.02 d of one of the dip's transits, p < 0.001). The test takes the smallest p over every
transit in the dip with no correction for the number of transits, so long dips get more chances to fail. In 1,500
grey 25%-deep injections per duration on clean stars of the pilot shard, it rejected grey, non-periodic dips that
were otherwise candidates:

| dip duration | candidates before the test | rejected by it |
|---|---|---|
| 1 d | 10 | 0 |
| 3 d | 38 | 6 (16%) |
| 10 d | 111 | 7 (6%) |
| 30 d | 320 | 53 (17%) |

This loss is already inside the published completeness numbers (completeness.py applies the same test), but its
cause was not identified. Correcting the test (for example, a trials factor for the number of transits, or
requiring most of the dip's transits to be shared) would change the pre-registered pipeline, so it needs a dated
amendment and a maintainer's decision, and the calibration on scrambled light curves must be repeated.
