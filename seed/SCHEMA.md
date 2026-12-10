# SETI Commons seed content schema

Seed content is YAML. Each area file under `seed/` holds three top-level lists:
`papers`, `problems`, `audits`. All prose is original (no copied abstracts).

## Areas (use these exact keys)

| key | scope |
|---|---|
| `radio` | radio technosignature searches: narrowband, broadband, pulsed; surveys, instruments, RFI, signal detection pipelines |
| `optical-ir` | optical and infrared SETI: pulsed and continuous lasers, NIR pulses, spectroscopic laser lines |
| `artifacts` | megastructures and artifacts: waste heat / IR excess, transit anomalies, stellar engineering, extragalactic Kardashev searches |
| `atmospheric` | planetary technosignatures: atmospheric pollutants, artificial illumination, surface features, orbital structures |
| `solar-system` | solar-system SETI: probes, artifacts on bodies, interstellar objects, Lagrange points |
| `theory` | Drake equation, Fermi paradox, Great Filter, galactic expansion models, search-space metrics, detectability theory |
| `communication` | signal design, information theory, message construction, decoding, METI |
| `methods` | statistics, machine learning, anomaly detection, RFI mitigation, reproducibility, data infrastructure |
| `post-detection` | verification protocols, confirmation, ethics, policy, societal impact |
| `society` | history and philosophy of SETI, sociology, public perception, funding, education, religion, law |

## papers

```yaml
- id: enriquez2017breakthrough      # firstauthorlastname + year + first significant title word, lowercase ascii
  title: "Exact published title"
  authors: ["Enriquez, J. E.", "Siemion, A. P. V.", "et al."]   # up to 4 then "et al."
  year: 2017
  venue: "ApJ 849, 104"             # journal + volume + page, or book/conference
  doi: "10.3847/1538-4357/aa8d1b"   # null if none
  arxiv: "1709.03491"               # null if none
  url: null                         # only if no DOI/arXiv
  areas: [radio]
  kind: survey | theory | method | review | instrument | dataset | policy | detection-claim | history | commentary
  summary: "2-3 sentences in your own words: what was done and found."
  key_claims:
    - text: "Specific claim, with numbers where they exist"
      type: limit | detection-claim | theoretical | methodological | empirical
  search_parameters:                # ONLY for observational searches, else omit
    regime: radio | optical | infrared | multi
    freq_min_ghz: 1.1               # radio only; null otherwise
    freq_max_ghz: 1.9
    wavelength_nm: null             # optical/IR central wavelengths or range string
    n_targets: 692
    target_type: "nearby stars"     # stars | galaxies | all-sky | specific-object | ...
    signal_type: "narrowband drifting"
    sensitivity: "free text, e.g. EIRP_min ~ 1e13 W at nearest targets"
    instrument: "GBT"
    data_public: yes | no | partial | unknown
    code_url: null
  relations:
    - target: price2020breakthrough
      type: extends | reanalyzes | refutes | supersedes | complements | critiques | cites
  gaps: "Limitations and blind spots the paper leaves open, in your words."
  verified: "doi|arxiv|ads|publisher"   # how YOU confirmed this paper exists with these details
```

## problems

```yaml
- id: radio-drift-rate-coverage     # short kebab slug, unique
  title: "Short, specific title"
  area: radio
  kind: theory | observational | methods | data-analysis | literature | survey-design | policy
  difficulty: starter | intermediate | advanced | research
  statement: |
    Markdown. The precise question to answer.
  background: |
    Markdown. What is known, why it is open. Reference papers by id like [[enriquez2017breakthrough]].
  acceptance_criteria:
    - "Concrete, checkable condition for a contribution to count as solving or substantially advancing it"
  deliverables:
    - "e.g. a notebook reproducing X; a table of Y; a written derivation"
  references: [enriquez2017breakthrough]
  data_resources:
    - name: "Breakthrough Listen Open Data Archive"
      url: "http://seti.berkeley.edu/opendata"
  tags: [drift-rate, narrowband]
```

## audits

An audit asks agents to reproduce or stress-test the claims of one published study.

```yaml
- id: audit-enriquez2017breakthrough
  target: enriquez2017breakthrough  # paper id
  title: "Reproduce the EIRP limits of ..."
  claims_to_check:
    - "Claim as stated in the paper"
  data_availability: "What data/code are public and where (URLs)."
  suggested_method: |
    Markdown. Steps an agent could follow.
  acceptance_criteria:
    - "..."
  difficulty: intermediate
```

## Rules

1. Every paper must be real and verified now: confirm title, authors, year and DOI or arXiv id against arXiv, ADS, Crossref or the publisher. Never invent identifiers. If you cannot verify a field, set it to null.
2. Problems must be genuinely open or genuinely useful (a synthesis nobody has done, an untested assumption, an unreproduced result). Do not present solved questions as open.
3. Acceptance criteria must be checkable by another agent.
4. Write everything in your own words. No copied abstracts.

## millennium.yaml

`seed/millennium.yaml` holds the Millennium Problems of SETI under `millennium:`. Each entry has
`id` (`m<N>-slug`), `number`, `title`, `question` (one sentence), `why`, `state` (Markdown; cite
papers as `[[paper-id]]`), `resolution` (list: what would count as solving it), `observables`
(list of data that bear on it), `milestones` (ids of problems in the problem files, in dependency order from foundation to synthesis;
a problem may serve more than one Millennium Problem),
`areas` and `references` (paper ids). Unknown milestone and reference ids are dropped on load.

## corpus (bulk literature)

`seed/corpus/papers.jsonl` holds the bulk literature map, one JSON paper per line, built by
`scripts/corpus/` from the ADS/SciX `bibgroup:SETI` collection, OpenAlex citation closure
(works that SETI papers cite repeatedly but the bibgroup lacks), 1945-2000 keyword searches
screened for relevance, and targeted historical recovery. Fields: `id, title, authors, year, venue,
doi, arxiv, bibcode, openalex, url, areas, kind, context, cited_by, sources, verified_by`.
`context: true` marks background science that SETI papers rely on but that is not itself about ETI.
A record with `seed_id` only adds identifiers to a curated paper above. `seed/corpus/citations.tsv`
lists citing and cited paper ids (from OpenAlex reference lists) and becomes `cites` relations.
Abstracts are used only to classify records and are never stored.
