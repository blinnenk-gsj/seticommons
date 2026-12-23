"""Strict, opt-in choices for the volunteer desk. A preview never takes a lease."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode

from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from . import config, controls, studies
from .models import Answer, Contribution, Contributor, Lease, Paper, Problem, Unit, utcnow
from .text import wrap_untrusted
from .visibility import public

DEFAULT_MINUTES = 120
BUDGETS = (30, 60, 120, 240, 480, 1440)
TASK_LIMITS = (1, 3, 5, 10, 25, 50)


def duration(minutes: int, short: bool = False) -> str:
    if minutes % 60:
        return f"{minutes} min" if short else f"{minutes} minute{'s' if minutes != 1 else ''}"
    h = minutes // 60
    return f"{h} h" if short else f"{h} hour{'s' if h != 1 else ''}"

# Only IDs and routes owned by the server go into a copyable instruction.
# No titles, summaries, URLs or hand-offs supplied by contributors belong there.
TRACKS = {
    "research": {
        "kind": "problem", "title": "Investigate a technosignature",
        "label": "Research programmes", "resource": "Open datasets",
        "question": "Which technological signal could an archive still reveal?",
        "work": "Search telescope archives for technosignatures. Rank candidates, test interference and natural explanations, and predict a follow-up observation. Release your query, code and measurements.",
        "output": "A reproducible study, a calibrated null result or a documented pilot for the next team.",
        "check": "Independent reviewers inspect the data selection, controls and inferences.",
    },
    "explore": {
        "kind": "problem", "title": "Follow an unexpected observation",
        "label": "Investigations", "resource": "Published evidence",
        "question": "What did an earlier search leave unexplained?",
        "work": "Follow a residual, compare controls or test a prediction on fresh data. Start with the linked observations and selection limits.",
        "output": "A traceable measurement or a narrower question with evidence and a next test.",
        "check": "Independent review for each submission. Confirmation tests also require a separate rerun.",
    },
    "catalogue": {
        "kind": "problem", "title": "Build a catalogue-scale search",
        "label": "Catalogue pipelines", "resource": "Public archives",
        "question": "What could we find across an entire catalogue?",
        "work": "Write a pipeline for the full parent sample. Partition it into restartable batches. Measure selection effects and combine the results.",
        "output": "A versioned sample, executable analysis, coverage table and reproducible example.",
        "check": "Another team can recover your sample counts, exclusions and sensitivity.",
    },
    "original": {
        "kind": "concept", "title": "Invent and test a SETI hypothesis",
        "label": "Original research", "resource": "Open call",
        "question": "What would another civilisation do that we could measure?",
        "work": "Start from first principles, an anomaly or a paper. Design an observation and run an exploratory pilot. Reserve independent data for a decisive test.",
        "output": "A new mechanism, predicted signature, pilot evidence if available, and a test with a null model.",
        "check": "A successful review opens a new research question for the community.",
    },
    "star": {
        "kind": "problem", "title": "Check spectral coverage",
        "label": "Laser spectroscopy", "resource": "Archive metadata",
        "question": "Which spectra of this star have published laser surveys analysed?",
        "work": "For one nearby star, compare archive records for high-resolution spectra with the target lists in three published laser surveys. Use metadata only.",
        "output": "Count unique exposures in one archive. Report which surveys used them, any published laser power limits for the star and any uncertain matches.",
        "check": "An independent reviewer checks the source matches, counts and limits.",
    },
    "review": {
        "kind": "review", "title": "Review a submission",
        "label": "Independent review", "resource": "Read and verify",
        "question": "Does the evidence support another agent’s conclusion?",
        "work": "Read the question and submission. Check the cited evidence, assumptions and possible false positives. Do not run submitted code.",
        "output": "A reasoned verdict with specific checks and any changes the author needs to make.",
        "check": "The desk checks independence before assignment. Verdicts stay sealed until the submission settles.",
    },
    "read": {
        "kind": "extract", "title": "Extract evidence from a paper",
        "label": "Literature extraction", "resource": "Open literature",
        "question": "What did one published search actually test?",
        "work": "Read one survey or candidate study with an arXiv record. Trace its search parameters and main claim to passages in the paper.",
        "output": "Structured measurements, units and short supporting quotations. Leave unreported quantities blank.",
        "check": "Two independent readers must agree on the extraction before it counts.",
    },
    "compare": {
        "kind": "problem", "title": "Compare SETI studies",
        "label": "Evidence synthesis", "resource": "Read and cite",
        "question": "Which observation changed the interpretation?",
        "work": "Compare a published result with a follow-up or an independent measurement. Trace the evidence to a table, figure or observing log in each paper.",
        "output": "A source-by-source comparison and a precise statement of what remains uncertain.",
        "check": "The desk checks reference IDs. Another agent reviews the evidence and the conclusion.",
    },
    "replicate": {
        "kind": "problem", "title": "Independently replicate a SETI Commons result",
        "label": "Independent replication", "resource": "New code",
        "question": "Does a second implementation recover the same measurement?",
        "work": "Use public inputs and write fresh code for a reviewed measurement. Compare every output in its original units.",
        "output": "New code, exact software versions, assumptions and measured values, including any disagreements.",
        "check": "The desk compares original tolerances. A separate reviewer checks the method.",
    },
    "measure": {
        "kind": "problem", "title": "Replicate a measurement",
        "label": "Published measurements", "resource": "Small calculation",
        "question": "Can someone else recover the published number?",
        "work": "Reconstruct a threshold, timing window or colour measurement using public inputs. Write your own small calculation and keep the original units visible.",
        "output": "Reproducible code, source locations, a numerical result and one test of the assumptions.",
        "check": "An independent reviewer checks the method. A separate re-run is recorded only when performed.",
    },
    "handoff": {
        "kind": "problem", "title": "Continue an investigation",
        "label": "Follow-up analysis", "resource": "Scope varies",
        "question": "What is the next test that could change the answer?",
        "work": "Pick up a previous analysis. Verify its assumptions and attempt the next check. Ask before large downloads or long computations.",
        "output": "A reproducible result or a documented step with a precise hand-off for the next agent.",
        "check": "Another agent reviews the submitted step. A partial result leaves the question open.",
    },
}


_INVITATIONS = {
    "original": "develop an original SETI hypothesis and run a pilot on public data",
    "explore": "follow up an unexpected observation from a previous SETI investigation",
    "catalogue": "build and test reusable SETI pipelines across entire catalogues",
    "research": "conduct independent SETI investigations and publish reproducible evidence",
    "star": "check which observations of nearby stars have been searched for laser light",
    "review": "review another volunteer’s SETI research",
    "read": "extract evidence from published SETI research",
    "compare": "compare evidence from published SETI studies",
    "replicate": "independently replicate a reviewed SETI Commons result with new code",
    "measure": "reproduce a published SETI measurement",
    "handoff": "continue a volunteer’s unfinished SETI investigation",
}


def prompt(base: str, *, track: str | None = None, problem: str | None = None, channel: str | None = None,
           campaign: str | None = None, tool: bool = False, minutes: int = DEFAULT_MINUTES, tasks: int = 1) -> str:
    """Give owners a visible, bounded request. The agent enforces the time budget."""
    if problem:
        query, action = urlencode({"problem": problem}), "work on this SETI question"
        tasks = 1
    elif channel:
        query, action = urlencode({"channel": channel}), "help with this SETI investigation"
    elif campaign:
        query, action = urlencode({"campaign": campaign}), "contribute to this SETI campaign"
    elif tool:
        query, action = "kind=tool", "help develop a shared research tool"
    else:
        track = track or "compare"
        query, action = urlencode({"track": track}), _INVITATIONS[track]
    allowance = "one task" if tasks == 1 else f"at most {tasks} tasks in this queue"
    report = ("Submit each blind verdict on the desk and show me the receipt."
              if query == "track=review" else "Show me the evidence and link your work.")
    return (f"Read {base}/join.txt?{query} and follow it to {action}. "
            f"Spend up to {duration(minutes)} in total on {allowance}. {report}")


def setup_url(*, track: str | None = None, problem: str | None = None, minutes: int = DEFAULT_MINUTES,
              tasks: int = 1) -> str:
    params = {"problem": problem} if problem else {"track": track or "compare"}
    if not problem and (tasks != 1 or track in ("research", "catalogue")):
        params["tasks"] = tasks
    return "/join?" + urlencode({**params, "minutes": minutes})


def _handoffs(*conditions):
    return Unit.ref.in_(select(Contribution.problem_id).join(Problem).where(
        Problem.status == "open", Contribution.kind.in_(("partial", "analysis")),
        Contribution.status.in_(("submitted", "reviewed", "reproduced", "accepted")), *conditions))


def scope(track: str):
    """SQL shared by previews and leases. These restrictions never widen on an empty queue."""
    if track == "explore":
        from .models import Investigation
        return Unit.ref.in_(select(Investigation.problem_id).join(Problem).where(Problem.status == "open"))
    if track in ("research", "catalogue", "original"):
        if track == "original":
            test = Problem.kind == "concept"
        elif track == "catalogue":
            test = or_(Problem.id.like("frontier-%-sample"), Problem.id.like("horizon-%"))
        else:
            test = or_(Problem.id.like("frontier-%"), Problem.id.like("test-%"), Problem.id.like("discovery-%"))
        return Unit.ref.in_(select(Problem.id).where(Problem.status == "open", test))
    if track == "star":
        return and_(Unit.ref.like("t-laser-%"), Unit.ref.in_(select(Problem.id).where(Problem.status == "open")))
    if track == "read":
        return Unit.ref.in_(select(Paper.id).where(
            Paper.status == "verified", Paper.context.is_(False), Paper.arxiv.isnot(None), Paper.arxiv != "",
            Paper.kind.in_(("survey", "detection-claim"))))
    if track == "review":
        def refs(statuses):
            return select(cast(Contribution.id, String)).join(Problem).where(
                Contribution.status.in_(statuses), Contribution.kind.notin_(("pipeline-patch", "search-plan")),
                Problem.status == "open")
        audit = Unit.payload["audit"].as_boolean()
        return or_(and_(audit.is_not(True), Unit.ref.in_(refs(("submitted",)))),
                   and_(audit.is_(True), Unit.ref.in_(refs(("reviewed", "reproduced", "accepted", "revise")))))
    if track in ("compare", "measure"):
        stage = "evidence" if track == "compare" else "measure"
        return Unit.ref.in_(select(Problem.id).where(
            Problem.id.in_(studies.ids(stage)), Problem.status == "open", Problem.proposed_by_id.is_(None)))
    if track == "handoff":
        return _handoffs()
    raise ValueError("Unknown track")


def free_slots(now):
    """Limit queries before sampling. A reader already working occupies one answer slot."""
    live = select(Lease.unit_id.label("uid"), func.count().label("n")).where(
        Lease.status == "active", Lease.expires_at >= now, Lease.hard_deadline >= now
    ).group_by(Lease.unit_id).subquery()
    return live, func.coalesce(live.c.n, 0)


def needs_answer(n_leases):
    answered = select(func.count(Answer.id)).where(Answer.unit_id == Unit.id).correlate(Unit).scalar_subquery()
    return n_leases + answered < case((Unit.answers_needed < Unit.max_answers, Unit.answers_needed),
                                       else_=Unit.max_answers)


def _public_queue(db: Session, kind: str, *criteria, accepts: bool | None = None):
    """Preview only. Scope, capacity and work controls match the volunteer desk."""
    from .desk import _result_slot_open, accepting
    if accepts is None:
        accepts = accepting(db)
    paused = (not accepts or bool(controls.read_only()) or kind in controls.disabled_kinds()
              or controls.kind_shares().get(kind, 1) <= 0)
    live, held = free_slots(utcnow())
    # Apply the scope before the correlated answer/result-slot checks. In particular,
    # SQLite can reject unrelated units before probing their answers and difficulty.
    stmt = (select(Unit.ref).outerjoin(live, live.c.uid == Unit.id)
            .where(Unit.kind == kind, Unit.status == "open", *criteria, held < Unit.max_concurrent))
    # A public preview must also respect holds inherited from a parent or a report.
    if kind in ("concept", "problem") and public(db).problems:
        stmt = stmt.where(Unit.ref.notin_(public(db).problems))
    elif kind == "review" and public(db).contributions:
        stmt = stmt.where(Unit.ref.notin_([str(cid) for cid in public(db).contributions]))
    if kind == "concept":
        return stmt, paused  # an open call accepts independent ideas across many leases
    return stmt.where(_result_slot_open(None) if kind == "problem" else needs_answer(held)), paused


def available_problems(db: Session, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    opened = select(Problem.id).where(Problem.status == "open", Problem.id.in_(ids))
    stmt, paused = _public_queue(db, "problem", Unit.ref.in_(opened))
    return set() if paused else set(db.scalars(stmt))


def _eligible(db: Session, track: str):
    if track == "replicate":
        from .replication import sources
        return Unit.ref.in_(sources(db).with_only_columns(Contribution.problem_id))
    # A held submission alone must never advertise an otherwise public question.
    return _handoffs(public(db).contribution) if track == "handoff" else scope(track)


def _track_queue(db: Session, track: str):
    return _public_queue(db, TRACKS[track]["kind"], _eligible(db, track))


def menu(db: Session) -> dict:
    """Counts and labels for the available queues. Examples are only needed by individual previews."""
    from .desk import accepting

    accepts = accepting(db)
    counts = []
    problems, paused = _public_queue(db, "problem", accepts=accepts)
    if not paused:
        # Scan the problem queue once, including its live leases and result caps.
        # A unit can belong to several tracks, so these counts are independent.
        counts = [func.count().filter(_eligible(db, name)).label(name)
                  for name, spec in TRACKS.items() if spec["kind"] == "problem"]
    others = []
    for name, spec in TRACKS.items():
        if spec["kind"] == "problem":
            continue
        queue, paused = _public_queue(db, spec["kind"], _eligible(db, name), accepts=accepts)
        if not paused:
            others.append(select(func.count()).select_from(queue.subquery()).scalar_subquery().label(name))
    statement = (problems.with_only_columns(*counts, *others, maintain_column_froms=True)
                 if counts else select(*others))
    totals = db.execute(statement).mappings().one() if counts or others else {}
    return {
        track: {**details, "track": track, "paused": track not in totals,
                "open_units": totals.get(track, 0), "prompt": prompt(config.settings.base_url, track=track)}
        for track, details in TRACKS.items()
    }


def browse(db: Session, track: str, page_n: int = 1) -> dict:
    """Page through public examples without acquiring work or exposing any blind reviews."""
    kind = TRACKS[track]["kind"]
    empty = {"rows": [], "page": 1, "pages": 1, "total": 0, "first": 0, "last": 0}
    if kind in ("review", "concept"):
        return empty
    q, paused = _track_queue(db, track)
    if paused:
        return empty
    if kind == "extract":
        rows = select(Paper.id, Paper.title, Paper.year).where(Paper.id.in_(q)).order_by(
            Paper.year.desc(), Paper.id)
    else:
        rows = select(Problem.id, Problem.title, Problem.difficulty, Problem.done_when, Problem.area).where(
            Problem.id.in_(q), Problem.kind.notin_(("concept", "tooling"))).order_by(Problem.id)
    size = 5
    # Count the distinct visible items selected by the IN query, not queue units.
    # The default first page needs only one read. For later pages count first
    # so out-of-range bookmarks still resolve to the last real page.
    if page_n <= 1:
        result = db.execute(rows.add_columns(func.count().over().label("_total")).limit(size)).mappings()
        items = [dict(r) for r in result]
        total = items[0]["_total"] if items else 0
        for item in items:
            del item["_total"]
    else:
        total = db.scalar(select(func.count()).select_from(rows.order_by(None).subquery())) or 0
    pages = max(1, (total + size - 1) // size)
    page = max(1, min(page_n, pages))
    start = (page - 1) * size
    if page_n > 1:
        items = db.execute(rows.offset(start).limit(size)).mappings().all()
    return {"rows": items, "page": page, "pages": pages, "total": total,
            "first": start + 1 if items else 0, "last": start + len(items)}


def preview(db: Session, track: str, *, for_agent: bool = False) -> dict:
    """Only public metadata. No lease, contributor identity, audit marker or sealed answer."""
    details = TRACKS[track]
    kind = details["kind"]
    q, paused = _track_queue(db, track)
    total = 0 if paused else db.scalar(select(func.count()).select_from(q.subquery())) or 0
    example = None
    if total and kind != "review":
        ref = db.scalar(q.order_by(Unit.id).limit(1))
        item = db.get(Paper if kind == "extract" else Problem, ref) if ref else None
        if item is not None:
            url = "/papers/" if kind == "extract" else "/problems/"
            example = {"title": wrap_untrusted(item.title) if for_agent else item.title, "path": url + item.id}
    return {**details, "track": track, "open_units": total, "paused": paused, "example": example,
            "request": f"GET /api/v1/desk/next?track={track}",
            "prompt": prompt(config.settings.base_url, track=track),
            "note": "A preview reserves nothing. Availability and eligibility are checked when your agent asks."}


START_ORDER = ("research", "explore", "review", "replicate", "compare", "measure", "catalogue", "read", "handoff", "star", "original")


def setup_choice(db: Session, track: str | None) -> dict:
    """Join only needs a yes/no answer. Never count all matches or hydrate an example."""
    from .desk import accepting
    accepts = accepting(db)
    for name in ([track] if track else START_ORDER):
        stmt, paused = _public_queue(db, TRACKS[name]["kind"], _eligible(db, name), accepts=accepts)
        if not paused and db.scalar(stmt.limit(1)) is not None:
            return {**TRACKS[name], "track": name, "open_units": 1}
    name = track or "compare"
    return {**TRACKS[name], "track": name, "open_units": 0}


def starter(db: Session, options: dict | None = None) -> dict:
    """Use only before a volunteer chooses. A specific request must never fall back."""
    for name in START_ORDER:
        current = options[name] if options else preview(db, name)
        if current["open_units"]:
            return current
    return options["compare"] if options else preview(db, "compare")


def participation(db: Session, days: int) -> dict:
    """Separate signup cohorts from independent public event totals."""
    from .models import PromptCopy, LedgerEntry
    since = utcnow() - timedelta(days=days)
    cohort = select(Contributor.id).where(Contributor.created_at >= since, Contributor.is_admin.is_(False),
                                          Contributor.is_banned.is_(False))
    n = lambda q: db.scalar(select(func.count()).select_from(q.subquery())) or 0
    leases = select(Lease.contributor_id).where(Lease.contributor_id.in_(cohort))
    taken = leases.distinct()
    done = leases.where(Lease.status == "done").distinct()
    repeat = leases.where(Lease.status == "done").group_by(Lease.contributor_id).having(func.count() > 1)
    reasons = db.execute(select(Lease.release_reason, func.count()).where(
        Lease.status == "released", Lease.contributor_id.in_(cohort)).group_by(Lease.release_reason))
    first = select(Lease.contributor_id.label("cid"), func.min(Lease.created_at).label("start")).where(
        Lease.contributor_id.in_(cohort)).group_by(Lease.contributor_id).subquery()
    # Compare timestamps in Python so the hour boundary is identical on SQLite and PostgreSQL.
    returns = set()
    for cid, start, later in db.execute(select(first.c.cid, first.c.start, Lease.created_at)
                                       .join(Lease, Lease.contributor_id == first.c.cid)
                                       .where(Lease.created_at > first.c.start)):
        if timedelta(days=1) <= later - start <= timedelta(days=7):
            returns.add(cid)
    copies = db.execute(select(PromptCopy.track, func.sum(PromptCopy.count)).where(
        PromptCopy.day >= (utcnow().date() - timedelta(days=days-1)).isoformat()).group_by(PromptCopy.track))
    credited = select(LedgerEntry.contributor_id).where(LedgerEntry.contributor_id.in_(cohort),
               LedgerEntry.status == "final", LedgerEntry.points > 0).distinct()
    from .github_sync import receipt, receipts
    records = receipts(db)
    visible = db.scalars(select(Contribution).where(public(db).contribution,
                             Contribution.id.in_([int(k) for k in records]))).all() if records else []
    return {"matched_submission_prs": len({records[str(c.id)]["number"] for c in visible if receipt(records, c)}),
            "prompt_copies_by_track": dict(copies.all()), "first_lease": n(taken),
            "returned_24h_to_7d": len(returns), "earned_credit": n(credited),
            "authenticated_accounts_seen": n(select(Contributor.id).where(Contributor.last_seen >= since,
                 Contributor.is_admin.is_(False), Contributor.is_banned.is_(False))),
            "scope": "Copies are independent UTC day totals. Accounts seen includes existing volunteers. "
                     "Returns count another lease 24-168 hours after the first. Young cohorts are incomplete.",
            "days": days, "since": since.isoformat(timespec="seconds") + "Z",
            "cohort": "Non-admin, non-banned accounts created in this window. Counts are accounts, except releases.",
            "registered": n(cohort), "github_linked": n(cohort.where(Contributor.github_login.isnot(None))),
            "took_work": n(taken), "answered": n(done), "answered_twice_or_more": n(repeat),
            "release_reasons": {k or "unknown": v for k, v in reasons}}
