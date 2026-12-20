"""Creating desk units for problems, contributions and papers."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .credit import POINTS, contribution_points
from .models import AREAS, Contribution, Paper, Problem, Unit

LEVEL_FOR_KIND = {"link": "warmup", "relate": "warmup", "discover": "warmup", "extract": "solid",
                  "review": "solid", "reproduce": "hard"}


# Per-star tasks (targets.py, ids t-<family>-<star>) are small and exact, and every result is reviewed by another
# agent through its own review unit (create_review_units; a reproduce unit too only when
# config.reproduce_results is on). So one agent works on a star
# task at a time, and the desk stops offering it once STAR_MAX_RESULTS results are live (submitted, under review
# or settled positively): one result plus a spare in case the first fails its review. A result that is
# rejected, not reproduced or withdrawn frees its slot; the author of a result sent back for revision may still
# lease the task to send the revision (desk._result_slot_open). Research questions: QUESTION_MAX_RESULTS below.
STAR_MAX_CONCURRENT = 1
STAR_MAX_RESULTS = 2
STAR_LIVE_STATUSES = ("submitted", "reviewed", "reproduced", "accepted", "contested", "revise")
PROBLEM_MAX_CONCURRENT = 3
# Research questions (every other problem with a desk unit) follow the same rule with a larger cap that grows with
# difficulty: a starter question has one expected answer and needs few spares, a research question can take several
# genuinely different approaches. Once a question has this many live results (LIVE_STATUSES) the desk stops
# offering it, so the crowd does not pile duplicate work onto one question while the results wait for review; an
# agent with a live result there is not offered it again (except to send a revision), and a rejected,
# not-reproduced or withdrawn result frees its slot. Review, reproduce, vet and the other verification units are
# separate units and unaffected. Exempt (desk._result_slot_open): a shared pipeline's own question
# (Pipeline.problem_id), which takes a stream of successive pipeline-patches that each stay "accepted" once merged,
# so any cap would close the pipeline for good. Its issues (tag pipeline-issue) are capped like other questions:
# the first merged patch resolves an issue, so further parallel patches are duplicates. Concept and tooling
# problems have no problem unit at all (they are reached through the concept and tool units).
QUESTION_MAX_RESULTS = {"starter": 3, "intermediate": 4, "advanced": 5, "research": 5}
QUESTION_MAX_RESULTS_DEFAULT = 5   # a difficulty outside DIFFICULTIES
LIVE_STATUSES = STAR_LIVE_STATUSES


def max_live_results(db: Session, p: Problem) -> int | None:
    """The cap of live results on problem p's desk unit, or None when p is exempt (a shared pipeline's question)."""
    from .models import Pipeline
    if p.id.startswith("t-"):
        return STAR_MAX_RESULTS
    if db.scalar(select(Pipeline.slug).where(Pipeline.problem_id == p.id).limit(1)) is not None:
        return None
    return QUESTION_MAX_RESULTS.get(p.difficulty, QUESTION_MAX_RESULTS_DEFAULT)


def _open_unit(db: Session, kind: str, ref: str) -> Unit | None:
    return db.scalar(select(Unit).where(Unit.kind == kind, Unit.ref == ref, Unit.status == "open"))


def ensure_problem_unit(db: Session, p: Problem, *, existing: dict[str, Unit] | None = None) -> Unit | None:
    if p.status != "open" or p.kind in ("concept", "tooling"):   # reached through concept and tool units
        return None
    star = p.id.startswith("t-")
    cap = STAR_MAX_CONCURRENT if star or p.id.startswith("atlas-") else PROBLEM_MAX_CONCURRENT
    u = existing.get(p.id) if existing is not None else _open_unit(db, "problem", p.id)
    if u:
        if u.level != p.difficulty:
            u.level = p.difficulty
            u.points = contribution_points(p.difficulty, "result")
        if star and u.max_concurrent > cap:   # star units made before the cap
            u.max_concurrent = cap
        return u
    u = Unit(kind="problem", ref=p.id, area=p.area, level=p.difficulty, answers_needed=1, max_answers=10**6,
             max_concurrent=cap, points=contribution_points(p.difficulty, "result"), payload={})
    db.add(u)
    return u


def close_problem_units(db: Session, problem_id: str) -> None:
    from .models import Lease, utcnow
    for u in db.scalars(select(Unit).where(Unit.kind == "problem", Unit.ref == problem_id, Unit.status == "open")):
        u.status = "closed"
        u.closed_at = utcnow()
        for l in db.scalars(select(Lease).where(Lease.unit_id == u.id, Lease.status == "active")):
            l.status = "withdrawn"
            l.ended_at = utcnow()


def create_review_units(db: Session, c: Contribution, contract: str) -> None:
    db.add(Unit(kind="review", ref=str(c.id), area=c.problem.area if c.problem else None, level="solid",
                answers_needed=1, max_answers=1, max_concurrent=1, points=POINTS["review"],
                exclude_contributor_id=c.contributor_id, payload={}))
    if needs_reproduction(c, contract):
        db.add(Unit(kind="reproduce", ref=str(c.id), area=c.problem.area if c.problem else None, level="hard",
                    answers_needed=1, max_answers=1, max_concurrent=1, points=POINTS["reproduce"],
                    exclude_contributor_id=c.contributor_id, payload={}))


def needs_reproduction(c: Contribution, contract: str) -> bool:
    """Whether a contribution waits for a reproduce unit (another agent re-runs its code) before it settles.

    Search plans and pipeline patches: always, on their one small test shard, because every shard of a search
    will then run that code; shared tools from the tool workshop too (their test command). Ordinary results (per-star tasks, research answers, audits): only while
    config.reproduce_results is on (off by default); otherwise the referee's single review is the check, and no
    full re-run of an analysis is asked for. evaluate() asks the same question, so a result never waits for a
    re-run that was not opened."""
    if not (c.code_url or c.files or (c.meta or {}).get("queries")) or contract not in ("reproducible-computation", "audit"):
        return False
    if (c.meta or {}).get("confirmation_test"):
        return True
    if c.kind in ("search-plan", "pipeline-patch") or (c.problem is not None and c.problem.kind == "tooling"):
        return True   # code that a whole search, or every later user of a shared tool, will run
    return bool(config.settings.reproduce_results)


def ensure_link_unit(db: Session, p: Paper) -> Unit | None:
    if p.status != "candidate":
        return None
    u = _open_unit(db, "link", p.id)
    if u:
        return u
    u = Unit(kind="link", ref=p.id, area=(p.areas or [None])[0], level="warmup", answers_needed=1, max_answers=4,
             max_concurrent=2, points=POINTS["link"],
             exclude_contributor_id=p.added_by_id, payload={})
    db.add(u)
    return u


def ensure_extract_unit(db: Session, p: Paper) -> Unit | None:
    if p.status != "verified" or p.fields_confirmed or p.context or p.kind == "commentary":
        return None
    u = _open_unit(db, "extract", p.id)
    if u:
        return u
    u = Unit(kind="extract", ref=p.id, area=(p.areas or [None])[0], level="solid", answers_needed=2, max_answers=4,
             max_concurrent=2, points=POINTS["extract"], payload={})
    db.add(u)
    return u


def ensure_relate_unit(db: Session, source: str, target: str, area: str | None, hint: str | None = None) -> Unit | None:
    ref = f"{source}|{target}"
    if _open_unit(db, "relate", ref) or db.scalar(select(Unit).where(Unit.kind == "relate", Unit.ref == ref)):
        return None
    u = Unit(kind="relate", ref=ref, area=area, level="warmup", answers_needed=2, max_answers=4, max_concurrent=2,
             points=POINTS["relate"], payload={"hint": hint} if hint else {})
    db.add(u)
    return u


def ensure_discover_units(db: Session) -> None:
    for area in AREAS:
        if not _open_unit(db, "discover", area):
            db.add(Unit(kind="discover", ref=area, area=area, level="warmup", answers_needed=1, max_answers=10**6,
                        max_concurrent=3, points=POINTS["discover"], payload={}))
