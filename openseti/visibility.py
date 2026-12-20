"""Public reading policy for questions, contributions and the candidates described in them.

A candidate can be named anywhere in a report. Withhold the whole report while a candidate
is held, including its title, certificate and activity feed entries. Authors' private API
reads and assigned blind reviews are separate from public lists.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import and_, event, or_, select, true, tuple_
from sqlalchemy.orm import Session

from .models import (
    EVENT_SHOWN, HIDDEN_PROBLEM_STATUSES, Candidate, Contribution, Contributor, Investigation, Event, Problem, Search, Setting, Unresolved,
)


def _except(column, blocked):
    return column.notin_(blocked) if blocked else true()


@dataclass
class Publication:
    """IDs withheld for this request. Filter in SQL before pagination, ranking and counting."""
    problems: set[str] = field(default_factory=set)
    contributions: set[int] = field(default_factory=set)
    searches: set[str] = field(default_factory=set)
    candidates: set[tuple[str, int]] = field(default_factory=set)

    @property
    def problem(self):
        return and_(Problem.status.notin_(HIDDEN_PROBLEM_STATUSES), _except(Problem.id, self.problems))

    @property
    def contribution(self):
        # A withdrawal remains public with its status. Moderation is a separate decision.
        return and_(Contribution.status.notin_(HIDDEN_PROBLEM_STATUSES),
                    _except(Contribution.id, self.contributions), _except(Contribution.problem_id, self.problems))

    @property
    def search(self):
        return _except(Search.id, self.searches)

    @property
    def candidate(self):
        return and_(_except(Candidate.search_id, self.searches),
                    _except(tuple_(Candidate.search_id, Candidate.idx), self.candidates))

    @property
    def unresolved(self):
        return and_(or_(Unresolved.followup_id.is_(None), _except(Unresolved.followup_id, self.problems)),
                    or_(Unresolved.problem_id.is_(None), _except(Unresolved.problem_id, self.problems)),
                    or_(Unresolved.contribution_id.is_(None),
                        Unresolved.contribution_id.in_(select(Contribution.id).where(self.contribution))),
                    or_(Unresolved.search_id.is_(None), _except(Unresolved.search_id, self.searches)))

    @property
    def feed(self):
        links = ([f"/contributions/{i}" for i in self.contributions] + [f"/problems/{p}" for p in self.problems]
                 + [f"/searches/{s}" for s in self.searches])
        return and_(EVENT_SHOWN, or_(Event.link.is_(None), _except(Event.link, links)))

    def hides(self, c: Contribution) -> bool:
        return (c.status in HIDDEN_PROBLEM_STATUSES or c.id in self.contributions
                or c.problem_id in self.problems)

    def held_rows(self, search_id: str) -> set[int]:
        return {index for sid, index in self.candidates if sid == search_id}


def _compute(db: Session) -> Publication:
    view = Publication()
    view.problems.update(db.scalars(select(Problem.id).where(Problem.status.in_(HIDDEN_PROBLEM_STATUSES))))
    # Withdrawals remain visible as historical records, but cannot supply
    # evidence for a new question. Skip the lineage scan on the common path.
    unavailable = set()
    for cid, status in db.execute(select(Contribution.id, Contribution.status).where(or_(
            Contribution.status.in_((*HIDDEN_PROBLEM_STATUSES, "withdrawn")),
            Contribution.contributor_id.in_(select(Contributor.id).where(Contributor.is_banned.is_(True)))))):
        if status in HIDDEN_PROBLEM_STATUSES:
            view.contributions.add(cid)
        else:
            unavailable.add(cid)
    if db.scalar(select(Setting.value).where(Setting.key == "candidate_hold")) is True:
        # Reports can include a name and location before an independent vetter creates a follow-up.
        for cid, candidates, verdicts in db.execute(select(
                Contribution.id, Contribution.meta["candidates"], Contribution.meta["candidate_verdicts"]
        ).where(Contribution.meta["candidates"].as_string().is_not(None))):
            if any(not (verdicts or {}).get(str(i)) for i in range(len(candidates or []))):
                view.contributions.add(cid)
    if not (view.problems or view.contributions or unavailable):
        return view
    leads = db.execute(select(Investigation.problem_id, Investigation.sources)).all()
    for pid, ids in leads:
        if unavailable.intersection(ids):
            view.problems.add(pid)
    if not (view.problems or view.contributions):
        return view

    # Follow only explicit dependencies. Load identifiers, never report bodies or referee text.
    parents = db.execute(select(Problem.id, Problem.parent_id).where(Problem.parent_id.is_not(None))).all()
    reports = db.execute(select(Contribution.id, Contribution.problem_id, Contribution.uses,
                                Contribution.meta["revision_of"].as_integer())).all()
    searches = db.execute(select(Search.id, Search.problem_id, Search.concept_id,
                                 Search.result["from_contribution"].as_integer())).all()
    followups = db.execute(select(Unresolved.contribution_id, Unresolved.problem_id, Unresolved.followup_id,
                                  Unresolved.search_id, Unresolved.idx)).all()
    while True:
        before = len(view.problems), len(view.contributions), len(view.searches)
        for pid, ids in leads:
            if view.contributions.intersection(ids):
                view.problems.add(pid)
        for pid, parent in parents:
            if parent in view.problems:
                view.problems.add(pid)
        for cid, pid, uses, previous in reports:
            if (pid in view.problems or previous in view.contributions
                    or any(k in view.contributions for k in uses or [])):
                view.contributions.add(cid)
        for sid, pid, concept, plan in searches:
            if pid in view.problems or concept in view.contributions or plan in view.contributions:
                view.searches.add(sid)
                view.problems.add(f"synthesis-{sid}"[:100])
        for cid, pid, followup, sid, idx in followups:
            if followup and (cid in view.contributions or pid in view.problems or sid in view.searches):
                view.problems.add(followup)
            if followup in view.problems or pid in view.problems:
                if cid is not None:
                    view.contributions.add(cid)
                if sid is not None:
                    view.candidates.add((sid, idx))
                    view.problems.add(f"synthesis-{sid}"[:100])
        if before == (len(view.problems), len(view.contributions), len(view.searches)):
            return view


def _clear(db, *_):
    db.info.pop("_publication", None)


def public(db: Session) -> Publication:
    """Share a consistent decision among a request's queries, never across transactions or writes."""
    if not event.contains(db, "after_flush", _clear):
        event.listen(db, "after_flush", _clear)
    cached = db.info.get("_publication")
    if cached is None or cached[0] is not db.get_transaction() or db.new or db.dirty or db.deleted:
        view = _compute(db)
        db.info["_publication"] = db.get_transaction(), view
        return view
    return cached[1]
