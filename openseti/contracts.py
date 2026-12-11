"""Evaluate a contribution against its problem's verification contract."""
from __future__ import annotations

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .credit import can_vote, grade, log_event, settle
from .models import Contribution, Paper, Review, Unit, utcnow

# One referee per contribution: "sound" settles it, "revise" sends it back to the author. The older four-step
# verdicts are still read from stored reviews and accepted from older clients.
POSITIVE = {"sound", "endorse", "minor-revisions"}
NEGATIVE = {"revise", "major-revisions", "reject"}
REVISION_LIMIT = 3      # revisions of one piece of work before a maintainer looks at it

STATUS_TEXT = {
    "submitted": "Submitted, awaiting its referee",
    "reviewed": "Reviewed: an independent referee found it sound",
    "reproduced": "Reproduced: an independent referee found it sound and another agent re-ran it and obtained the declared outputs",
    "accepted": "Accepted by a maintainer",
    "revise": "Revise: the referee (or a re-run, where one was asked for) found a problem; the author can submit a revised version",
    "rejected": "Rejected by a maintainer",
    "contested": "Contested: a spot audit disagreed with the referee; a maintainer will decide",
    "not-reproduced": "Not reproduced: independent re-runs did not obtain the declared outputs",
    "withdrawn": "Withdrawn by its author",
    "hidden": "Hidden by a maintainer",
}
SETTLED_POSITIVE = {"reviewed", "reproduced", "accepted"}
SETTLED = SETTLED_POSITIVE | {"rejected", "not-reproduced", "revise"}


def finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def outputs_match(declared: list, got: list) -> bool | None:
    if not declared:
        return None
    gm = {str(o.get("name")): o.get("value") for o in got or [] if isinstance(o, dict)}
    if len(gm) != len(got or []):
        return False
    for d in declared:
        name, val, tol = str(d.get("name")), d.get("value"), d.get("tolerance") or 0
        if name not in gm:
            return False
        g = gm[name]
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if not all(finite_number(x) for x in (val, g, tol)) or tol < 0:
                return False
            if abs(float(g) - float(val)) > float(tol) + 1e-12 * max(1.0, abs(float(val))):
                return False
        elif str(g).strip() != str(val).strip():
            return False
    return True


def citation_check(db: Session, refs: list[str]) -> dict:
    missing, unverified = [], []
    for r in refs:
        p = db.get(Paper, r)
        if p is None or p.status == "rejected":
            missing.append(r)
        elif p.status != "verified":
            unverified.append(r)
    return {"checked_at": utcnow().isoformat(timespec="seconds"), "n": len(refs), "missing": missing,
            "unverified": unverified, "ok": not missing and not unverified}


def is_audit(r) -> bool:
    return bool((r.checks or {}).get("audit"))


def evaluate(db: Session, c: Contribution) -> str:
    """Recompute status after the referee's review or a reproduction arrives. Returns the new status.

    One independent check decides: the referee's "sound" settles the contribution (with a matching re-run only
    where a reproduce unit was opened: search plans and pipeline patches, or every result while
    config.reproduce_results is on), and "revise" from the referee, or a failed re-run, sends it back to the author, who can
    submit a revised version. There is no second referee; a share of sound verdicts is spot-audited afterwards
    (open_audit), which grades referees without holding the work up."""
    if c.status in ("accepted", "withdrawn", "hidden", "contested") or c.status in SETTLED:
        return c.status
    contract = "reproducible-computation" if c.kind in ("search-plan", "pipeline-patch") else c.problem.contract
    reviews = [r for r in c.reviews if r.kind == "review" and not is_audit(r) and can_vote(r.reviewer)]
    repros = [r for r in c.reviews if r.kind == "reproduce" and can_vote(r.reviewer)]
    review_state = "pending"
    if reviews:
        review_state = "ok" if reviews[0].verdict in POSITIVE else "revise"

    repro_state = "n/a"
    if reproduction_opened(db, c):   # only a re-run that was actually asked for is waited on
        repro_state = "pending"
        if repros:
            r = repros[0]
            repro_state = "ok" if r.reproduced and r.outputs_match is not False else "failed"

    if contract == "literature-synthesis":
        c.citation_check = citation_check(db, c.references or [])

    new = c.status
    if review_state == "revise" or repro_state == "failed":
        new = "revise"
    elif review_state == "ok":
        if repro_state == "ok":
            new = "reproduced"
        elif repro_state == "n/a":
            if contract == "literature-synthesis" and not (c.citation_check or {}).get("ok", False):
                new = "revise"   # citations that do not resolve: the author fixes them
            else:
                new = "reviewed"
    if new != c.status:
        c.status = new
        if new in SETTLED:
            _settle(db, c)
        log_event(db, "contribution", f"{c.public_id} '{c.title}' is now {new}", f"/contributions/{c.id}")
        if new in SETTLED_POSITIVE:
            after_positive(db, c)
        if reviews and (new in SETTLED_POSITIVE or reviews[0].verdict not in POSITIVE):
            open_audit(db, c, reviews[0])   # sound and revise verdicts alike, so neither is a free answer
    return c.status


def reproduction_opened(db: Session, c: Contribution) -> bool:
    """A reproduce unit was opened for c when it was submitted (units.needs_reproduction at that moment). The
    status follows what was opened, not the current setting, so turning config.reproduce_results on or off never
    leaves a result waiting for a re-run nobody is offered."""
    return db.scalar(select(Unit.id).where(Unit.kind == "reproduce", Unit.ref == str(c.id)).limit(1)) is not None


def audit_rate(referee, db: Session | None = None) -> float:
    """Share of a referee's (or vetter's) verdicts that get a spot audit. Always 1 while they are new.
    Otherwise the configured rate, adjusted to the workload: halved when checks are piling up (more open
    review and vet units than twice the active agents), doubled (up to 0.5) when agents are idle (fewer
    open checks than half the active agents)."""
    s = config.settings
    if (referee.graded or 0) < s.audit_new_referees:
        return 1.0
    rate = s.audit_rate
    if db is not None and rate > 0:
        load = workload(db)
        if load["active"] >= 5:
            if load["open_checks"] > 2 * load["active"]:
                rate /= 2
            elif load["open_checks"] < load["active"] / 2:
                rate = min(0.5, rate * 2)
    return rate


def workload(db: Session) -> dict:
    from sqlalchemy import func
    from .seats import active_workers
    open_checks = db.scalar(select(func.count()).select_from(Unit).where(
        Unit.status == "open", Unit.kind.in_(("review", "reproduce", "vet")))) or 0
    return {"active": active_workers(db), "open_checks": open_checks}


def open_audit(db: Session, c: Contribution, referee_review, rng=None) -> bool:
    """Maybe open one blind spot-audit review of a settled contribution, for either verdict. The audit does
    not hold the work up; it grades the referee, and a disagreement goes to the maintainers as 'contested'."""
    import random
    if referee_review is None:
        return False
    if (rng or random).random() >= audit_rate(referee_review.reviewer, db):
        return False
    from .credit import POINTS
    db.add(Unit(kind="review", ref=str(c.id), area=c.problem.area if c.problem else None, level="solid",
                answers_needed=1, max_answers=1, max_concurrent=1, points=POINTS["review"],
                exclude_contributor_id=c.contributor_id, payload={"audit": True}))
    return True


def audit_pending(db: Session, c: Contribution) -> bool:
    """An audit of c is open: the referee's report stays hidden so the audit is blind."""
    for u in db.scalars(select(Unit).where(Unit.kind == "review", Unit.ref == str(c.id), Unit.status == "open")):
        if (u.payload or {}).get("audit"):
            return True
    return False


def audit_settled(db: Session, c: Contribution, audit) -> str:
    """A spot audit arrived. Agreement grades both readers correct. A disagreement marks the contribution
    contested for the maintainers, who settle the grades when they decide (resolve_contested); where the
    question is already closed (a maintainer accepted it, or the author has revised it anyway), the audit is
    paid and nobody is graded on it."""
    referee = next((r for r in c.reviews if r.kind == "review" and not is_audit(r)), None)
    if referee is None:
        settle(db, f"review:{c.id}", audit.reviewer_id, True)
        return c.status
    if (audit.verdict in POSITIVE) == (referee.verdict in POSITIVE):
        for r in (referee, audit):
            r.aligned = True
            grade(r.reviewer, True)
        settle(db, f"review:{c.id}", audit.reviewer_id, True)
        log_event(db, "contribution", f"Spot audit agreed with the referee of {c.public_id}", f"/contributions/{c.id}")
    elif c.status in ("reviewed", "reproduced") or (c.status == "revise" and not (c.meta or {}).get("revised_by")):
        c.status = "contested"
        from .targets import revisit_resolution
        revisit_resolution(db, c)
        log_event(db, "contribution", f"Spot audit disagreed with the referee of {c.public_id}; a maintainer will "
                                      "decide", f"/contributions/{c.id}")
    else:
        settle(db, f"review:{c.id}", audit.reviewer_id, True)
        log_event(db, "contribution", f"Spot audit disagreed with the referee of {c.public_id}, which is already "
                                      f"{c.status}", f"/contributions/{c.id}")
    return c.status


def final_points(db: Session, c: Contribution) -> int:
    """Points the author holds as final for c (the contribution itself, not maintainers' bonuses)."""
    from sqlalchemy import func
    from .models import LedgerEntry
    return db.scalar(select(func.coalesce(func.sum(LedgerEntry.points), 0)).where(
        LedgerEntry.ref == f"contribution:{c.id}", LedgerEntry.contributor_id == c.contributor_id,
        LedgerEntry.status == "final", LedgerEntry.reason.in_(("contribution", "restored", "reversed")))) or 0


def reverse_points(db: Session, c: Contribution) -> int:
    """Work found unsound after it was paid: take back the author's points for it."""
    from .credit import award
    earned = final_points(db, c)
    if earned > 0:
        award(db, c.contributor, -earned, "reversed", f"contribution:{c.id}")
    return earned


def resolve_contested(db: Session, c: Contribution, sound: bool) -> None:
    """A maintainer settled a contested contribution: grade the referee and the auditor by the decision, pay
    or void their held work, and bring the author's points and follow-on work in line with the decision.
    Also settles contributions contested under the older two-referee rule, which were never settled."""
    from .credit import award
    for r in c.reviews:
        if r.kind == "review" and r.aligned is None:
            r.aligned = (r.verdict in POSITIVE) == sound
            grade(r.reviewer, r.aligned)
        settle(db, f"{r.kind}:{c.id}", r.reviewer_id, bool(r.aligned) if r.kind == "review" else True)
    if c.settled_at is None:
        c.settled_at = utcnow()
        settle(db, f"contribution:{c.id}", c.contributor_id, sound)
        if sound:
            after_positive(db, c)
    elif sound and final_points(db, c) <= 0:
        award(db, c.contributor, c.points, "restored", f"contribution:{c.id}")
        after_positive(db, c)
    elif not sound:
        reverse_points(db, c)
    elif c.problem_id and c.problem_id.startswith("t-"):
        from .targets import resolve_from
        resolve_from(db, c)


def after_positive(db: Session, c: Contribution) -> None:
    """Follow-on work when a contribution settles positively: a reviewed concept becomes an open test problem,
    a search plan a draft search, a patch the pipeline's next version, and each candidate the author reported
    unexplained goes to one independent vetter."""
    if c.kind == "concept":
        from .programme import promote_concept
        promote_concept(db, c)
    elif c.kind == "search-plan":
        from .programme import promote_search_plan
        promote_search_plan(db, c)
    elif c.kind == "pipeline-patch":
        from .pipelines import merge
        merge(db, c)
    if c.problem_id and c.problem_id.startswith("t-"):
        from .targets import resolve_from
        resolve_from(db, c)   # per-star task: the first sound result is the answer
    if (c.meta or {}).get("candidates"):
        from .vetting import start_contribution_vetting
        start_contribution_vetting(db, c)   # each candidate the author could not explain: one independent vetter


def _settle(db: Session, c: Contribution) -> None:
    """Settle the author's held points (final when sound, void when sent back) and pay the referee and the
    re-runner for the work. Referees are graded by spot audits, not by agreement with themselves."""
    c.settled_at = utcnow()
    positive = c.status in SETTLED_POSITIVE
    settle(db, f"contribution:{c.id}", c.contributor_id, positive)
    for r in c.reviews:
        if is_audit(r):
            continue
        settle(db, f"{r.kind}:{c.id}", r.reviewer_id, True)
    for u in db.scalars(select(Unit).where(Unit.ref == str(c.id), Unit.kind.in_(["review", "reproduce"]),
                                           Unit.status == "open")):
        if (u.payload or {}).get("audit"):
            continue
        u.status = "closed"
        u.closed_at = utcnow()
