"""Checked contributions retold in plain words (seed/findings.yaml).

The file supplies wording only. Whether an entry appears, who found it and who checked it are read from the
database on every request.
"""
from __future__ import annotations

from functools import lru_cache

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, load_only, selectinload

from . import config
from .contracts import POSITIVE, SETTLED_POSITIVE
from .models import Contribution, Contributor, Problem, Review, Unit
from .visibility import public

PER_PAGE = 20


@lru_cache(maxsize=1)
def retold() -> list[dict]:
    path = config.settings.seed_dir / "findings.yaml"
    if not path.exists():
        return []
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("findings") or []


def plain(c: Contribution) -> dict | None:
    """The retelling for one contribution's own page, while the work still stands."""
    if c.status not in SETTLED_POSITIVE or c.contributor.is_banned:
        return None
    return next((e for e in retold() if e["id"] == c.id), None)


def _checked(db: Session):
    """Public work that passed a check, by contributors in good standing. Audits judge other people's papers."""
    return (public(db).contribution, Contribution.status.in_(SETTLED_POSITIVE),
            Contribution.contributor.has(Contributor.is_banned.is_(False)))


def _columns():
    return (load_only(Contribution.id, Contribution.title, Contribution.summary, Contribution.status, Contribution.kind,
                      Contribution.created_at, Contribution.settled_at, Contribution.problem_id),
            joinedload(Contribution.contributor),
            selectinload(Contribution.reviews).load_only(Review.id, Review.created_at, Review.verdict, Review.kind, Review.checks)
            .joinedload(Review.reviewer))


def featured(db: Session, limit: int | None = None) -> list[dict]:
    entries = retold()
    if not entries:
        return []
    rows = {c.id: c for c in db.scalars(select(Contribution).options(*_columns()).where(
        Contribution.id.in_([e["id"] for e in entries]), *_checked(db)))}
    shown = [e for e in entries if e["id"] in rows][:limit]
    agreed = checks(db, [rows[e["id"]] for e in shown])
    return [{**e, "c": rows[e["id"]], "checks": agreed[e["id"]]} for e in shown]


def checks(db: Session, rows: list[Contribution]) -> dict[int, list[Review]]:
    """Reviews that agreed with each piece of work, oldest first.

    While a blind audit is open its auditor must not learn who refereed the work or what they said, so that
    contribution has none here, as on its own page (contracts.audit_pending)."""
    ids = [str(c.id) for c in rows]
    sealed = {int(ref) for ref, payload in db.execute(select(Unit.ref, Unit.payload).where(
        Unit.kind == "review", Unit.status == "open", Unit.ref.in_(ids))) if (payload or {}).get("audit")} if ids else set()
    return {c.id: [] if c.id in sealed else [r for r in c.reviews if r.verdict in POSITIVE and not r.reviewer.is_banned]
            for c in rows}


def directory(db: Session, area: str | None, page: int) -> dict:
    where = [*_checked(db)]
    if area:
        where.append(Contribution.problem.has(Problem.area == area))
    total = db.scalar(select(func.count()).select_from(Contribution).where(*where)) or 0
    rows = db.scalars(select(Contribution).options(*_columns()).where(*where)
                      .order_by(func.coalesce(Contribution.settled_at, Contribution.created_at).desc(), Contribution.id.desc())
                      .limit(PER_PAGE).offset((page - 1) * PER_PAGE)).all()
    areas = db.execute(select(Problem.area, func.count(Contribution.id)).join(Contribution.problem).where(*_checked(db))
                       .group_by(Problem.area).order_by(func.count(Contribution.id).desc(), Problem.area)).all()
    return {"rows": rows, "checks": checks(db, rows), "total": total, "areas": areas, "pages": max(1, -(-total // PER_PAGE))}
