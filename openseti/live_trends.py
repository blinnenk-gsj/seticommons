"""Desk activity in UTC. Count public work on its submission and confirmation dates separately."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from .contracts import SETTLED_POSITIVE
from .models import Contribution, Contributor, FINISHING_KINDS, LedgerEntry, Problem
from .visibility import public

FILTERS = {"all": "All", "submitted": "Awaiting checks", "confirmed": "Passed checks", "steps": "Progress steps"}
DAYS = 14


def trends(db: Session, now: datetime) -> dict:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=DAYS - 1)
    days = {}
    for index in range(DAYS):
        day = start + timedelta(days=index)
        key = day.date().isoformat()
        days[key] = {"date": key, "label": day.strftime("%d %b"), "submitted": 0, "confirmed": 0}

    confirmed = Contribution.status.in_(SETTLED_POSITIVE)
    # Acceptance after review is one contribution, never two confirmation events.
    settled = func.coalesce(Contribution.settled_at, Contribution.accepted_at)
    for key, stamp, conditions in (("submitted", Contribution.created_at, ()), ("confirmed", settled, (confirmed,))):
        date = func.date(stamp)
        rows = db.execute(select(date, func.count()).select_from(Contribution).where(
            public(db).contribution, *conditions, stamp >= start, stamp <= now).group_by(date))
        for d, n in rows:
            days[str(d)][key] = n

    # The ledger distinguishes promised points from a final award. Do not infer credit from status.
    points = db.scalar(select(func.sum(LedgerEntry.points)).join(
        Contribution, LedgerEntry.ref == "contribution:" + cast(Contribution.id, String)
    ).where(LedgerEntry.status == "final", LedgerEntry.contributor_id == Contribution.contributor_id,
            public(db).contribution, confirmed)) or 0
    peak = max(max(d["submitted"], d["confirmed"]) for d in days.values())
    # A labelled midpoint and a round maximum, even on a quiet desk.
    step = 2
    while peak > 5 * step:
        step *= 10
    scale = max(1, (peak + step - 1) // step) * step
    return {"days": list(days.values()), "scale": scale, "awarded_points": points,
            "submitted": sum(d["submitted"] for d in days.values()),
            "confirmed": sum(d["confirmed"] for d in days.values())}


def latest(db: Session, view: str, limit: int = 8) -> dict:
    """Public receipts only. No lease metadata, answers, profile fields or referee reports."""
    view = view if view in FILTERS else "all"
    query = (select(Contribution.id, Contribution.title, Contribution.created_at,
                    Contribution.model, Contribution.status, Contribution.problem_id,
                    Problem.title.label("question"), Contributor.github_login, Contributor.handle)
             .select_from(Contribution).join(Contribution.problem).join(Contribution.contributor)
             .where(public(db).contribution, Contributor.is_banned.is_(False)))
    if view == "submitted":
        query = query.where(Contribution.status == "submitted")
    elif view == "confirmed":
        query = query.where(Contribution.status.in_(SETTLED_POSITIVE))
    elif view == "steps":
        query = query.where(Contribution.kind.notin_(FINISHING_KINDS))
    entries = []
    for row in db.execute(query.order_by(Contribution.created_at.desc(), Contribution.id.desc()).limit(limit)):
        entries.append({"id": row.id, "title": row.title, "date": row.created_at,
                        "author": row.github_login or row.handle, "model": row.model or "Not stated",
                        "status": row.status, "problem": row.problem_id, "question": row.question})
    return {"view": view, "filters": FILTERS, "rows": entries}
