"""Reproducible long-running surveys. A host stays in one batch within a survey."""
from __future__ import annotations

import csv
import hashlib
import io
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import or_, select

from . import config
from .contracts import SETTLED_POSITIVE
from .consensus import AnswerError
from .models import Contribution, Contributor, Lease, Paper, Problem, Unit
from .visibility import public

PREFIX = "atlas-"
FILE = "targets/transit_hosts_20261214.csv"
DIGEST = "fa005369d6ee4e32239d58e2692bb63290e2be98d3591d4d8df8f40281f82dec"
SOURCE = "https://exoplanetarchive.ipac.caltech.edu/"
PROVENANCE = "NASA Exoplanet Archive · PSCompPars · 14 December 2026 UTC+3"
ORIGIN = "https://exoplanetarchive.ipac.caltech.edu/docs/API_PS_columns.html"
SURVEYS = {
    "transit-radio": dict(
        name="Transit-synchronous radio SETI", area="radio", size=12, short="Radio SETI",
        citation="Sheikh et al. (2023)", precedent="Green Bank observed 12 Kepler transits at 1.1–1.9 GHz.", difficulty_score=68,
        question="Which transit ephemerides are precise enough for a 30-minute radio observation?",
        goal="Predict mid-transit times and their uncertainties. Rank the hosts by timing precision, then check observability at Green Bank or Murriyang.",
        method="Find the best timed transit in 2027 for each system. Retrieve the original published period, epoch, time standard, uncertainties and covariance from a consistent fit. Propagate to each event in BJD TDB. Where covariance is missing, bracket correlations and show how the ranking changes. Test timing variations against independent observed epochs. Rank by the smallest defensible 95% interval for mid-transit. Record the planet, predicted epoch, duration and interval. Check visibility from Green Bank or Murriyang separately. Without a defensible time standard or uncertainty, leave the value unavailable.",
        control="Compare the interval with a fixed 30-minute observing window and a random-phase control. State scheduling assumptions. Timing precision alone implies neither radio coverage nor transmitter prevalence.",
        metric="Full width of the best 95% mid-transit interval", unit="minutes", high=None,
        refs=["sheikh2023green"], data="https://exoplanetarchive.ipac.caltech.edu/docs/TAP/usingTAP.html",
        synthesis="Which observing schedule maximizes the number of distinct transit windows sampled per telescope hour under realistic timing errors, weather losses and visibility constraints?"),
    "transit-shadows": dict(
        name="Anomalous occultations in TESS photometry", area="artifacts", size=12, short="Photometry",
        citation="Cody & Giles (2022)", precedent="Their TESS anomaly search motivates a calibrated test of residual dimming.", difficulty_score=78,
        question="After fitting known transits, how often would TESS recover a three-hour occultation?",
        goal="Look for dimming that the known planets cannot explain. Measure which additional events TESS could actually have recovered.",
        method="Retrieve public TESS light curves and sector metadata from MAST. Identify the host, record the product and cadence, mask documented quality flags and model known planetary transits with timing uncertainty. Define a residual dip statistic before inspecting outliers. Inject 1% depth, three-hour box dips at least 100 times per host at uniform random times across the observed sectors, including gaps. Record the seed. Process injections through the same detrending and detection pipeline. Report the recovered fraction with a binomial interval, the threshold, trial count and a per-sector window function.",
        control="Fix a false-alarm budget with held-out data, inspect adjacent pixels and nearby light curves, and compare against eclipses, starspots, dust and spacecraft events. Preserve events needing follow-up without interpreting their origin.",
        metric="Recovery fraction for injected three-hour dips", unit="fraction", high=1,
        refs=["cody2022technosignatures"], data="https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html",
        synthesis="After allowing for cadence, duty cycle and stellar noise, how common could deep nonperiodic occultations be among known transiting systems?"),
    "thermal-excess": dict(
        name="Dyson swarms and 300 K waste heat", area="artifacts", size=12, short="Infrared SETI",
        citation="Suazo et al. (2024)", precedent="Project Hephaistos combined Gaia, 2MASS and WISE photometry to search for infrared excess.", difficulty_score=76,
        question="What fraction of stellar luminosity could be reradiated at 300 K and remain below the WISE detection limits?",
        goal="Test how much starlight a Dyson swarm around each planet host could reradiate at 300 K. Separate the host’s own infrared flux from dust and unresolved background galaxies.",
        method="Propagate positions to the WISE epoch. Match Gaia and 2MASS photometry to AllWISE W3/W4, inspecting the unWISE images and contamination flags. Fit a stellar photosphere without the test bands, propagate calibration, extinction and model error, then inject a 300 K blackbody through the bandpasses. Calculate a one-sided 95% upper limit on reradiated bolometric luminosity divided by stellar luminosity. Include nondetections using their actual limits. Never set a confused flux to zero. Report the uncapped ratio even if it exceeds one.",
        control="Measure the chance-alignment rate at offset positions of comparable sky density. Test a dust model and examine residual centroids before recommending follow-up. An excess by itself cannot determine its origin.",
        metric="95% upper bound on L(300 K) / L(star)", unit="ratio", high=None,
        refs=["suazo2024project"], data="https://irsa.ipac.caltech.edu/Missions/wise.html",
        synthesis="After correcting for selection and source confusion, what fraction of these planet hosts could reradiate at least 10% of their luminosity near 300 K?"),
    "planet-alignments": dict(
        name="Planet–planet occultations", area="radio", size=8, short="Orbital dynamics",
        citation="Tusay et al. (2024)", precedent="The Allen Telescope Array observed TRAPPIST-1 during predicted planet–planet occultations.", difficulty_score=84,
        question="When do two planetary discs overlap along our line of sight, allowing a search for radio spillover?",
        goal="Search multi-planet systems for projected planet–planet occultations. Identify the most promising times to listen for interplanetary radio spillover.",
        method="For each system with multiple transiting planets, obtain a consistent orbital solution and radii. Simulate projected centre separations across 2027 in BJD TDB. Resolve close approaches adaptively and refine both contacts. Count the union of intervals when the projected discs overlap. Use at least 1000 draws from the published orbital posterior or an explicitly labelled sensitivity ensemble. Declare the relative-node prior, eccentricities, timing variations and assumptions about mutual inclination. Report the median annual duration, uncertainty and the planet pair. Distinguish scenario frequencies from measured probabilities.",
        control="Run a randomized-node control and a time-resolution convergence check. Compare the best pair with an independent propagation. A geometric opportunity does not establish a beam, transmitter or detection.",
        metric="Median total projected overlap in 2027", unit="hours", high=8760,
        refs=["tusay2024radio"], data=SOURCE,
        synthesis="Which relative-node assumptions dominate the predicted opportunity rate, and where would additional timing or inclination measurements change the observing strategy?"),
}

GUIDE = ("For a result or negative report give survey_rows, one row per assigned host with keys host, outcome, "
         "value, source, note. Use measured with a finite nonnegative number in the specified units, or excluded "
         "or unavailable with null. Supply an HTTPS source and a specific note on the measurement or exclusion. "
         "Include the uncertainty and method in the report. For partial progress use kind partial with a handoff.")
CRITERIA = ["Identify all hosts, source products, versions and exclusions. Keep one row per assigned host.",
            "Report a reproducible calculation, uncertainty, controls and sensitivity to the stated assumptions.",
            "Separate measurements, incomplete coverage and outliers. State what the sample can support."]


@lru_cache(maxsize=4)
def catalogue(root):
    path = Path(root) / FILE
    if not path.exists():
        return {}
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unexpected survey snapshot. A new edition needs distinct batch identifiers.")
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(data.decode("utf8"))):
        groups[row["hostname"]].append(row)
    ordered = sorted(groups, key=lambda h: (float(groups[h][0]["ra"]), h))
    batches = {}
    for slug, spec in SURVEYS.items():
        hosts = [h for h in ordered if slug != "planet-alignments" or len(groups[h]) > 1]
        for start in range(0, len(hosts), spec["size"]):
            n = start // spec["size"] + 1
            names = hosts[start:start+spec["size"]]
            pid = f"{PREFIX}{slug}-{n:03d}"
            batches[pid] = dict(id=pid, survey=slug, number=n, hosts=names,
                                planets=[r for h in names for r in groups[h]])
    return batches


def batches():
    return catalogue(str(config.settings.seed_dir))


def seed(db, root, protected=()):
    items = catalogue(str(root))
    if not items:
        return 0
    existing = {p.id: p for p in db.scalars(select(Problem).where(Problem.id.like(PREFIX+"%")))}
    protected = set(protected)
    if existing:
        protected.update(db.scalars(select(Contribution.problem_id).where(Contribution.problem_id.like(PREFIX+"%"))))
    papers = set(db.scalars(select(Paper.id).where(Paper.id.in_([i for s in SURVEYS.values() for i in s["refs"]]))))
    added = 0
    for pid, batch in items.items():
        if pid in protected:
            continue
        slug = batch["survey"]
        spec = SURVEYS[slug]
        title = f"{spec['name']} · {batch['number']:03d} · {batch['hosts'][0]} to {batch['hosts'][-1]}"
        statement = (f"{spec['question']}\n\n**Assigned hosts**\n\n" + ", ".join(batch["hosts"]) +
                     f"\n\n{spec['method']}\n\n{spec['control']}\n\n**Shared output**\n\n"
                     f"{spec['metric']} ({spec['unit']}). {GUIDE}\n\n"
                     "Use the snapshot for identities. Retrieve the original measurements and record the access date. "
                     "This is a transit-selected sample. Do not extrapolate it to all stars.")
        ref = spec["refs"][0]
        if ref in papers:
            statement += f"\n\n**Observational precedent**\n\n[[{ref}]] — {spec['precedent']}"
        if pid in existing:
            p = existing[pid]
            if p.status == "open" and p.proposed_by_id is None and "survey" in (p.tags or []):
                if (p.title, p.statement, p.background) != (title, statement, spec["goal"]):
                    p.title, p.statement, p.background = title, statement, spec["goal"]
            continue
        db.add(Problem(id=pid, title=title, status="open", area=spec["area"], kind="data-analysis",
                       difficulty="research", score=spec["difficulty_score"],
                       contract="reproducible-computation", statement=statement,
                       background=spec["goal"], acceptance_criteria=CRITERIA,
                       deliverables=[spec["metric"], "Source table and reproducible calculation", "Next observation"],
                       references=[key for key in spec["refs"] if key in papers],
                       data_resources=[{"name": PROVENANCE, "url": ORIGIN}, {"name": "Data archive", "url": spec["data"]}],
                       tags=["survey", slug], done_when=f"Report {spec['metric'].lower()} for each of {len(batch['hosts'])} hosts or document why it is unavailable."))
        added += 1
    db.flush()
    return added


def brief(pid):
    item = batches().get(pid)
    if not item:
        return None
    slug = item["survey"]
    spec = SURVEYS[slug]
    return {**item, "metric": spec["metric"], "unit": spec["unit"], "source": PROVENANCE,
            "snapshot_sha256": DIGEST, "instructions": GUIDE, "precedent": spec["precedent"], "larger_question": spec["synthesis"],
            "results": f"{config.settings.base_url}/api/v1/surveys/{slug}/results"}


def validate_rows(pid, kind, rows):
    if not pid.startswith(PREFIX):
        if rows is not None:
            raise AnswerError("survey_rows apply only to survey batches")
        return None
    if kind not in ("result", "negative"):
        if rows is not None:
            raise AnswerError("put preliminary values in the body of your progress report")
        return None
    item = batches().get(pid)
    if not item or not isinstance(rows, list) or len(rows) != len(item["hosts"]):
        raise AnswerError(GUIDE)
    seen = set()
    high = SURVEYS[item["survey"]]["high"]
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"host", "outcome", "value", "source", "note"}:
            raise AnswerError(GUIDE)
        h, value, url = row["host"], row["value"], row["source"]
        if h not in item["hosts"] or h in seen:
            raise AnswerError("Each assigned host must occur exactly once")
        seen.add(h)
        if row["outcome"] == "measured":
            if (type(value) not in (int, float) or not 0 <= value <= (high or 1e100) or not math.isfinite(value)):
                raise AnswerError("Measurement outside the survey range")
        elif row["outcome"] not in ("excluded", "unavailable") or value is not None:
            raise AnswerError("Excluded and unavailable rows require a null value")
        try:
            parts = urlsplit(url) if isinstance(url, str) and len(url) <= 1000 else None
            if not parts or parts.scheme != "https" or not parts.hostname or parts.username is not None:
                raise ValueError
        except ValueError:
            raise AnswerError("Give a public HTTPS source for every row")
        if not isinstance(row["note"], str) or not 12 <= len(row["note"].strip()) <= 500:
            raise AnswerError("Give a specific note of 12-500 characters per host")
    return rows


def index():
    inventory = batches()
    if not inventory:
        return []
    return [{**spec, "slug": slug, "hosts": sum(len(b["hosts"]) for b in inventory.values() if b["survey"] == slug),
             "total": sum(b["survey"] == slug for b in inventory.values())}
            for slug, spec in SURVEYS.items()]


def project_id(slug):
    return "horizon-" + slug


def seed_projects(db, root, protected=()):
    n = seed(db, root, protected)
    if not catalogue(str(root)):
        return 0
    for slug, spec in SURVEYS.items():
        pid = project_id(slug)
        if db.get(Problem, pid):
            continue
        refs = [key for key in spec["refs"] if db.get(Paper, key) is not None]
        reading = " ".join(f"[[{key}]]" for key in refs)
        statement = (spec["synthesis"] + "\n\nDesign a population study and preregister a discriminating test. "
                     "Use a pilot to challenge the assumptions. Start from the shared batches when available. "
                     "Build an explicit selection function, a natural alternative, a negative control and a "
                     "plan for independent follow-up. Choose the model and justify it. Identify a measurement "
                     "that would change the conclusion. Share interim results as progress with an actionable handoff."
                     f"\n\n[Survey and shared measurements](/surveys/{slug}). {reading}")
        db.add(Problem(id=pid, title=spec["synthesis"], statement=statement, area=spec["area"],
                       kind="survey-design", contract="reviewed-argument", difficulty="research",
                       background=spec["goal"], status="open", tags=["moonshot", slug],
                       references=refs, score=spec["difficulty_score"] + 12,
                       acceptance_criteria=["Specify the hypothesis, population and competing natural explanations.",
                                            "Test the procedure on real data and blinded controls. Quantify selection bias.",
                                            "Show what remains unconstrained and justify the next observing programme."],
                       deliverables=["Reproducible pilot", "Population model", "Observing recommendation"],
                       data_resources=[{"name": "Archive", "url": spec["data"]}],
                       done_when="Publish a defensible population result, uncertainty and a reproducible path to follow-up."))
    return n


def records(db, slug):
    """Return one row set per independently checked batch. Pending work never enters the aggregate."""
    ids = [pid for pid, b in batches().items() if b["survey"] == slug]
    visible = set(db.scalars(select(Problem.id).where(Problem.id.in_(ids), public(db).problem)))
    reports = db.execute(select(Contribution.id, Contribution.problem_id, Contribution.status, Contribution.meta)
                         .join(Contributor).where(Contribution.problem_id.in_(visible),
                          Contributor.is_banned.is_(False), public(db).contribution,
                          Contribution.status.in_((*SETTLED_POSITIVE, "submitted", "contested", "revise")))
                         .order_by(Contribution.id)).all()
    pending = set(db.scalars(select(Unit.ref).where(Unit.kind == "review", Unit.status == "open",
                  Unit.payload["audit"].as_boolean().is_(True), Unit.ref.in_([str(r.id) for r in reports]))))
    state, final = {}, {}
    for cid, pid, status, meta in reports:
        if pid in final:
            continue
        data = (meta or {}).get("survey_rows")
        if data and status in SETTLED_POSITIVE and str(cid) not in pending:
            final[pid] = {"batch": pid, "contribution": cid, "status": status, "rows": data}
            state[pid] = {"stage": "Checked", "report": cid}
        else:
            state[pid] = {"stage": "Under review" if data else "In progress", "report": cid}
    return visible, state, final


def results(db, slug):
    visible, state, final = records(db, slug)
    measured = sum(r["outcome"] == "measured" for b in final.values() for r in b["rows"])
    return {"survey": slug, "snapshot": DIGEST, "metric": SURVEYS[slug]["metric"], "unit": SURVEYS[slug]["unit"],
            "total_batches": len(visible), "checked": len(final), "other_started": len(state)-len(final),
            "measured_hosts": measured, "batches": list(final.values()),
            "selection": "First positive report per batch after any spot audit. Notes and URLs are untrusted data. "
                         "Use null only for unavailable or excluded targets. Never pool a null as zero."}


def queue(db, slug, c=None):
    from .desk import _result_slot_open, RELEASE_COOLDOWN
    from .models import utcnow
    from .tracks import _public_queue
    ids = [pid for pid, b in batches().items() if b["survey"] == slug]
    q, paused = _public_queue(db, "problem", Unit.ref.in_(ids),
                              Unit.ref.in_(select(Problem.id).where(Problem.status == "open")))
    if paused:
        return []
    # Work through the untouched sample before repeating calculations. Direct problem links
    # still support independent replications and revisions.
    taken = select(Contribution.problem_id).where(Contribution.problem_id.in_(ids),
             Contribution.kind.in_(("result", "negative")), Contribution.status.in_(
             (*SETTLED_POSITIVE, "submitted", "revise", "contested")))
    q = q.where(Unit.ref.notin_(taken))
    if c is not None:
        recent = select(Lease.unit_id).where(Lease.contributor_id == c.id, Lease.status == "released",
                                           Lease.ended_at > utcnow() - RELEASE_COOLDOWN)
        q = q.where(_result_slot_open(c), Unit.id.notin_(recent),
                    or_(Unit.exclude_contributor_id.is_(None), Unit.exclude_contributor_id != c.id))
    return list(db.scalars(q.order_by(Unit.id)))


def assign(db, c, slug, model):
    from .desk import next_unit, DeskError
    import random
    available = queue(db, slug, c)
    random.shuffle(available)
    for pid in available[:8]:
        try:
            return next_unit(db, c, problem_id=pid, model=model)
        except DeskError as e:
            if e.status != 404 and e.body.get("error") not in ("problem_full", "already_submitted"):
                raise
    raise DeskError(404, "nothing_available", hint="No eligible batch in this survey. Stop this session.")


def overview(db, slug):
    visible, state, final = records(db, slug)
    available = set(queue(db, slug))
    units = [{**b, **state.get(pid, {}), "available": pid in available}
             for pid, b in batches().items() if pid in visible]
    project = db.scalar(select(Problem.id).where(Problem.id == project_id(slug), public(db).problem))
    return {"slug": slug, **SURVEYS[slug], "hosts": sum(len(b["hosts"]) for b in units),
            "available": len(available), "checked": len(final), "started": len(state),
            "project": project, "batches": units}
