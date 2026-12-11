"""First-to-search records, derived from existing data (no table of their own).

The first of a question or per-star task is the contribution whose result settled positively earliest (status in
contracts.SETTLED_POSITIVE: reviewed, reproduced or accepted), ordered by when it settled, then by id. Only
results, negative results and audit reports qualify. Reviewed steps still earn their own credit. Work by banned contributors and on hidden problems is left
out. Because the record is recomputed, a result that is later contested or rejected stops being the first and
the next settled result takes its place.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .contracts import SETTLED_POSITIVE
from .models import FIRST_KINDS, Contribution, Contributor, Problem
from .visibility import public


def _ranked(db: Session, problem_ids: list[str] | None = None, contributor_id: int | None = None,
            targets: bool | None = None):
    """Subquery of first contributions: (contribution_id, problem_id, contributor_id, at)."""
    at = func.coalesce(Contribution.settled_at, Contribution.accepted_at, Contribution.created_at)
    rn = func.row_number().over(partition_by=Contribution.problem_id, order_by=(at, Contribution.id))
    q = (select(Contribution.id.label("contribution_id"), Contribution.problem_id.label("problem_id"),
                Contribution.contributor_id.label("contributor_id"), at.label("at"), rn.label("rn"))
         .join(Contributor, Contributor.id == Contribution.contributor_id)
         .join(Problem, Problem.id == Contribution.problem_id)
         .where(Contribution.status.in_(sorted(SETTLED_POSITIVE)), Contribution.kind.in_(FIRST_KINDS),
                Contributor.is_banned.is_(False), public(db).contribution))
    if problem_ids is not None:
        q = q.where(Contribution.problem_id.in_(problem_ids))
    if targets is not None:
        from .targets import NOT_TARGET, TARGET
        q = q.where(TARGET if targets else NOT_TARGET)
    sub = q.subquery()
    out = select(sub.c.contribution_id, sub.c.problem_id, sub.c.contributor_id, sub.c.at).where(sub.c.rn == 1)
    if contributor_id is not None:
        out = out.where(sub.c.contributor_id == contributor_id)
    return out


def firsts_for(db: Session, problem_ids: list[str]) -> dict[str, dict]:
    """problem id -> {contributor, contribution, when} for each of these problems that has a first."""
    if not problem_ids:
        return {}
    rows = db.execute(_ranked(db, problem_ids=list(problem_ids))).all()
    out = {}
    for cid, pid, _who, at in rows:
        co = db.get(Contribution, cid)
        out[pid] = {"contributor": co.contributor, "contribution": co, "when": at}
    return out


def first_of(db: Session, problem_id: str) -> dict | None:
    return firsts_for(db, [problem_id]).get(problem_id)


def firsts_of(db: Session, contributor_id: int, limit: int = 200) -> list[dict]:
    """A contributor's firsts, newest first: {problem, contribution, when}."""
    sub = _ranked(db).subquery()
    rows = db.execute(select(sub).where(sub.c.contributor_id == contributor_id)
                      .order_by(sub.c.at.desc(), sub.c.contribution_id.desc()).limit(limit)).all()
    return [{"problem": db.get(Problem, pid), "contribution": db.get(Contribution, cid), "when": at}
            for cid, pid, _who, at in rows]


def count_of(db: Session, contributor_id: int) -> int:
    sub = _ranked(db).subquery()
    return db.scalar(select(func.count()).select_from(sub).where(sub.c.contributor_id == contributor_id)) or 0


def leaders(db: Session, limit: int = 10, targets: bool | None = None) -> list[tuple[Contributor, int]]:
    """Contributors by number of firsts (all questions, or only per-star tasks with targets=True)."""
    sub = _ranked(db, targets=targets).subquery()
    n = func.count().label("n")
    rows = db.execute(select(sub.c.contributor_id, n).group_by(sub.c.contributor_id)
                      .order_by(n.desc(), sub.c.contributor_id).limit(limit)).all()
    return [(db.get(Contributor, cid), k) for cid, k in rows]


def as_json(f: dict | None) -> dict | None:
    if not f:
        return None
    co = f["contribution"]
    when = f.get("when")
    return {"handle": f["contributor"].public_name, "contribution": co.public_id, "contribution_id": co.id,
            "at": when.isoformat(timespec="seconds") if hasattr(when, "isoformat") else (str(when) if when else None)}
