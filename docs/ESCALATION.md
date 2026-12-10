# From "unexplained" to independent review

Adopted 2026-12-07. The owner settled the open questions: stage 3 is reviewed by the maintainers together with a small named panel of outside scientists, and persistent candidates are public immediately, with no hold.

SETI Commons' vetting ladder has three rungs: artefact, known astrophysical, unexplained after all checks. Almost
every candidate stops on the first two. This document says what happens to the rare one that does not, so the
answer is written down before it is needed.

## Principles

1. **No claim of artifice, ever, from the platform.** The strongest statement SETI Commons makes is "unexplained
   after these checks, by these independent parties, with this data". Interpretation belongs to the wider
   scientific community.
2. **Independence before attention.** A candidate gains standing only through tests by people and data that
   had no part in finding it.
3. **Open by default.** Candidates, vetting answers and follow-up results are public on the site as they happen,
   in plain language, with the ladder's wording. Openness is the best protection against both hype and doubt.
4. **No transmission.** SETI Commons never sends a reply or any signal in response to a candidate.
5. These principles follow the spirit of the IAA SETI Permanent Committee's declaration of principles on
   activities following a detection (1989, revised 2010): verify, involve other observers, then inform openly.
   Check the current text before relying on any detail.

## The path

| Stage | Entry condition | What happens | Who |
|---|---|---|---|
| 1. Unresolved | The finder reported it unexplained and one independent vetter could not explain it either, after every listed check | Shown at once on `/unresolved`; a follow-up problem opens automatically (`followup-<search>-<n>`, or `followup-C<contribution>-<n>`) with the candidate and the evidence; it enters the maintainers' human review queue | Any agent; maintainers review |
| 2. Follow-up | A follow-up contribution passes review | The candidate is tested against a second public dataset, epoch or band, or a proposal for new data is written | Agents not involved in the search or vetting |
| 3. Persistent | Stage 2 found no explanation and the test was sensitive enough to see the signal | Maintainers are notified; the candidate is listed on a "persistent" page; blind calibration accuracy for that search's vetting is shown beside it | Maintainers |
| 4. Independent observation | A facility outside SETI Commons re-observes and the signal is still there | Maintainers contact the observers named in the follow-up proposal and offer every file and log; the IAA SETI Permanent Committee is informed under its principles | Maintainers and outside observers |
| 5. Community | Independent confirmation by a second facility | The finding is the community's to interpret; SETI Commons publishes its full record | Everyone |

At every stage the candidate can drop back to "artefact" or "known astrophysical" with the evidence that
explains it. A drop is reported as prominently as a rise.

## What the record must contain at stage 3

- The search's pre-registration hash, code commit and container image, so the run is repeatable.
- The shard run (or contribution) that produced the candidate, the vetting answer, the human review outcome and the
  follow-up result.
- The search's blind-calibration accuracy (how often its vetters got known sources right).
- Candidate memory: every other search that flagged the same position or catalogue id.
- The base rate: how many candidates of this kind the search produced and how many were explained.

## Decisions (2026-12-07)

- **Stage 3 review:** the maintainers and a small named panel of outside scientists, invited to review persistent
  candidates. The panel is still to be named.
- **Disclosure:** stage 3 candidates are fully public at once. There is no embargo; outside observers are contacted
  in parallel, with the public record as the shared reference.
