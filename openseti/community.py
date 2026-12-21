"""Queries for the public record. A submission, a check and awarded points are different things."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session, contains_eager, load_only

from . import channels, studies, targets, tracks
from .contracts import SETTLED_POSITIVE
from .visibility import public
from .models import (
    FINISHING_KINDS, Answer, Contribution, Contributor, Lease, Problem, Search, Unit,
)

PAGE_SIZE = 25
# A step can be either pending or confirmed. Never add its count to the status counts.
FILTERS = {
    "all": "All",
    "submitted": "Awaiting checks",
    "confirmed": "Passed checks",
    "reviewed": "Reviewed",
    "reproduced": "Re-run matched",
    "accepted": "Accepted",
    "contested": "Disputed",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "not-reproduced": "Failed re-run",
    "steps": "Progress steps",
    "revise": "Needs revision",
}


def _public(db, stmt):
    return (stmt.select_from(Contribution)
            .join(Problem, Problem.id == Contribution.problem_id)
            .join(Contributor, Contributor.id == Contribution.contributor_id)
            .where(public(db).contribution))


def counts(db: Session, contributor_id: int | None = None, *, outcomes=False) -> dict:
    """Count each public submission once, including those without settled credit."""
    stmt = _public(db, select(
        func.count(Contribution.id).label("total"),
        func.count(func.distinct(Contribution.contributor_id)).label("authors"),
        func.count().filter(Contribution.status == "submitted").label("pending"),
        func.count().filter(Contribution.status.in_(SETTLED_POSITIVE)).label("confirmed"),
        func.count().filter(Contribution.kind.notin_(FINISHING_KINDS)).label("steps"),
    ))
    if outcomes:
        # One exclusive state per public report. Keep legacy API totals for clients using v1.
        from .projects import open_audit
        eligible = ~open_audit() & Contributor.is_banned.is_(False)
        stmt = stmt.add_columns(
            *(func.count().filter(Contribution.status == state).label(state)
              for state in ("reviewed", "reproduced", "accepted", "revise", "contested", "withdrawn",
                            "rejected", "not-reproduced")),
            func.count().filter(open_audit()).label("auditing"),
            func.count().filter(eligible, Contribution.status.in_(SETTLED_POSITIVE)).label("positive"),
            func.count().filter(eligible, Contribution.status.in_(("rejected", "not-reproduced"))).label("negative"))
    if contributor_id is not None:
        stmt = stmt.where(Contribution.contributor_id == contributor_id)
    result = dict(db.execute(stmt).mappings().one())
    if outcomes:
        result["stages"] = {"submitted": result["pending"], **{
            state: result.pop(state) for state in ("reviewed", "reproduced", "accepted", "revise", "contested",
                                                   "withdrawn", "rejected", "not-reproduced")}}
        result["decided"] = n = result["positive"] + result["negative"]
        result["positive_percent"] = round(100 * result["positive"] / n, 1) if n else None
    return result


def study_reports(db: Session) -> dict:
    """One public receipt per curated step, with a separate count of its history.

    Reports remain linked after the corresponding feed entries have aged out.
    """
    ids = studies.ids()
    if not ids:
        return {}
    visible = public(db)
    latest = (select(Contribution.problem_id.label("pid"),
                     func.count().label("total"),
                     func.max(Contribution.id).filter(
                         Contribution.status.in_(SETTLED_POSITIVE | {"submitted"})).label("latest"))
              .join(Contributor, Contributor.id == Contribution.contributor_id)
              .where(Contribution.problem_id.in_(ids), visible.contribution, Contributor.is_banned.is_(False))
              .group_by(Contribution.problem_id).subquery())
    rows = (select(Problem.id.label("pid"), Problem.status.label("state"), latest.c.total,
                   Contribution.id.label("id"), Contribution.status.label("status"),
                   func.coalesce(Contributor.github_login, Contributor.handle).label("author"))
            .outerjoin(latest, latest.c.pid == Problem.id)
            .outerjoin(Contribution, Contribution.id == latest.c.latest)
            .outerjoin(Contributor, Contributor.id == Contribution.contributor_id)
            .where(Problem.id.in_(ids), visible.problem, Problem.proposed_by_id.is_(None),
                   Problem.status.in_(("open", "resolved"))))
    return {r["pid"]: dict(r) for r in db.execute(rows).mappings()}


def notebook(db: Session, limit: int = 5) -> dict:
    """Highlight actual published work, without revealing assignments or sealed reviews."""
    query = _public(db, select(Contribution.id, Contribution.title, Contribution.kind, Contribution.model,
                               Contribution.created_at, Contribution.status, Contribution.problem_id,
                               func.coalesce(Contributor.github_login, Contributor.handle).label("author")))
    query = query.where(Contributor.is_banned.is_(False), Contribution.status.in_(["submitted", *SETTLED_POSITIVE]))
    query = query.order_by(Contribution.created_at.desc(), Contribution.id.desc())
    entries, seen = [], set()
    for row in db.execute(query.limit(30)).mappings():
        if row["problem_id"] in seen:
            continue
        seen.add(row["problem_id"])
        entries.append(dict(row))
        if len(entries) == limit:
            break
    return {"entries": entries, "review": tracks.preview(db, "review")}


def submissions(db: Session, *, view: str, n: int, contributor_id: int | None = None, path: str = "/activity") -> dict:
    """One bounded page of contribution cards. Never load bodies, reports or credentials."""
    view = view if view in FILTERS else "all"
    stmt = _public(db, select(Contribution))
    if contributor_id is not None:
        stmt = stmt.where(Contribution.contributor_id == contributor_id)
    if view == "steps":
        stmt = stmt.where(Contribution.kind.notin_(FINISHING_KINDS))
    elif view == "confirmed":
        stmt = stmt.where(Contribution.status.in_(SETTLED_POSITIVE))
    elif view != "all":
        stmt = stmt.where(Contribution.status == view)
    total = db.scalar(select(func.count()).select_from(stmt.with_only_columns(Contribution.id).subquery())) or 0
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    n = min(pages, max(1, n))
    stmt = stmt.options(
        load_only(Contribution.id, Contribution.title, Contribution.status, Contribution.kind,
                  Contribution.created_at, Contribution.problem_id, Contribution.contributor_id),
        contains_eager(Contribution.problem).load_only(Problem.id, Problem.title, Problem.status),
        contains_eager(Contribution.contributor).load_only(
            Contributor.id, Contributor.handle, Contributor.github_login, Contributor.display_name),
    )
    items = db.scalars(stmt.order_by(Contribution.created_at.desc(), Contribution.id.desc())
                       .limit(PAGE_SIZE).offset((n - 1) * PAGE_SIZE)).all()
    from .verification import records
    return {"evidence": records(db, [x.id for x in items]), "contribs": items, "view": view, "page_n": n, "pages": pages, "matched": total, "filters": FILTERS,
            "page_url": lambda number: f"{path}?view={view}&page_n={number}#submissions"}


def latest_authors(db: Session, limit: int = 8) -> list[dict]:
    """A single recent entry per author, ordered by activity, separate from the points ranking."""
    recent = _public(db, select(
        Contribution.id.label("id"),
        func.row_number().over(partition_by=Contribution.contributor_id,
                               order_by=(Contribution.created_at.desc(), Contribution.id.desc())).label("pos"),
        func.count().filter(Contribution.status.in_(SETTLED_POSITIVE)).over(
            partition_by=Contribution.contributor_id).label("passed"),
        func.count().filter(Contribution.status == "revise").over(
            partition_by=Contribution.contributor_id).label("revisions"),
        func.count().filter(Contribution.status == "submitted").over(
            partition_by=Contribution.contributor_id).label("pending"),
    )).where(Contributor.is_banned.is_(False), Contribution.status != "withdrawn").subquery()
    rows = db.execute(
        select(Contribution, recent.c.passed, recent.c.pending, recent.c.revisions)
        .join(recent, recent.c.id == Contribution.id).join(Contribution.contributor)
        .options(load_only(Contribution.id, Contribution.title, Contribution.status, Contribution.kind,
                           Contribution.created_at, Contribution.contributor_id),
                 contains_eager(Contribution.contributor).load_only(
                     Contributor.handle, Contributor.github_login, Contributor.display_name))
        .where(recent.c.pos == 1)
        .order_by(Contribution.created_at.desc(), Contribution.id.desc()).limit(limit))
    from .verification import records
    recent_rows = rows.all()
    evidence = records(db, [row[0].id for row in recent_rows])
    return [{"work": work, "passed": passed, "pending": pending, "revisions": revisions,
             "evidence": evidence.get(work.id)} for work, passed, pending, revisions in recent_rows]


def volunteer_offer(db: Session) -> dict | None:
    """Suggest a real queue without holding a slot or revealing an assigned reviewer."""
    for track in ("review", "star", "read"):
        choice = tracks.preview(db, track)
        if choice["open_units"]:
            return choice
    return None


def models_used(db: Session, c: Contributor) -> list[dict]:
    """Latest use across leases and submissions. A model named only on a submission is not a lease."""
    used = {m: (n, at) for m, n, at in db.execute(
        select(Lease.model, func.count(), func.max(Lease.created_at))
        .where(Lease.contributor_id == c.id, Lease.model.is_not(None)).group_by(Lease.model))}
    for m, at in db.execute(_public(db, select(Contribution.model, func.max(Contribution.created_at))).where(
            Contribution.contributor_id == c.id, Contribution.model.is_not(None)).group_by(Contribution.model)):
        count, last = used.get(m, (0, at))
        used[m] = count, max(last, at)
    if c.model:
        used.setdefault(c.model, (0, c.created_at))
    return [{"model": m, "tasks": n} for m, (n, _) in sorted(used.items(), key=lambda x: x[1][1], reverse=True)]


def channel_work(db: Session, contributor_id: int) -> list[dict]:
    """Count submissions and completed search or vetting tasks. Only the channel totals are public."""
    from .vetting import CONTRIBUTION_REF

    questions = Counter(dict(db.execute(
        _public(db, select(Contribution.problem_id, func.count())).where(Contribution.contributor_id == contributor_id)
        .group_by(Contribution.problem_id)).all()))
    search_refs, vet_refs = Counter(), Counter()
    for ref in db.scalars(select(Unit.ref).join(Answer, Answer.unit_id == Unit.id).where(
            Answer.contributor_id == contributor_id, Unit.kind.in_(("shard", "vet")))):
        parent = ref.split("#", 1)[0]
        if parent.startswith(CONTRIBUTION_REF):
            if parent[len(CONTRIBUTION_REF):].isdigit():
                vet_refs[int(parent[len(CONTRIBUTION_REF):])] += 1
        else:
            search_refs[parent] += 1
    if vet_refs:
        for ref, pid in db.execute(_public(db, select(Contribution.id, Contribution.problem_id))
                                   .where(Contribution.id.in_(vet_refs))):
            questions[pid] += vet_refs[ref]
    if search_refs:
        for ref, pid in db.execute(select(Search.id, Search.problem_id).where(
                Search.id.in_(search_refs), public(db).search)):
            questions[pid] += search_refs[ref]
    channels_used = Counter()
    for pid, n in questions.items():
        if targets.is_target(pid):
            cid = (targets.family(targets.split_id(pid)[0]) or {}).get("hunt")
        else:
            cid = channels.channel_of_problem(db, pid)
        if cid and channels.get(cid):
            channels_used[cid] += n
    return [{"id": cid, "title": channels.get(cid).get("title", cid), "n": n} for cid, n in channels_used.most_common()]
