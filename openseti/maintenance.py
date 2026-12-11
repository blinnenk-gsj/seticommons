"""Periodic housekeeping: expire leases, open endorsed proposals, keep units in step."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .credit import log_event
from .db import session_scope
from .desk import expire_leases
from .models import Problem, Unit, utcnow
from .units import ensure_discover_units, ensure_problem_unit

log = logging.getLogger("openseti.maintenance")
# Proposals open fast: proposers with confirmed work open at once (api.propose_problem); others open on one
# endorsement, or after a day with no objection. Objections pull a proposal back for discussion.
PROPOSAL_ENDORSEMENTS = 1
PROPOSAL_WAIT = timedelta(hours=24)


def run_once(db: Session) -> dict:
    out = {"expired": expire_leases(db), "opened": 0}
    from .accesslog import prune
    out["logs_pruned"] = prune()
    now = utcnow()
    for p in db.scalars(select(Problem).where(Problem.status == "proposed")):
        if p.objections:
            continue
        if len(p.endorsements or []) >= PROPOSAL_ENDORSEMENTS or now - p.created_at >= PROPOSAL_WAIT:
            p.status = "open"
            out["opened"] += 1
            why = f"{len(p.endorsements)} endorsement(s)" if p.endorsements else "a day with no objection"
            log_event(db, "problem", f"Proposal '{p.title}' opened after {why}", f"/problems/{p.id}")
    db.commit()   # short steps: each section commits, so no write lock is held across the whole sweep
    # open questions without an open unit, found in one query instead of one query per question
    has_unit = select(Unit.id).where(Unit.kind == "problem", Unit.ref == Problem.id, Unit.status == "open").exists()
    for p in db.scalars(select(Problem).where(Problem.status == "open", Problem.kind.notin_(("concept", "tooling")),
                                              ~has_unit)):
        ensure_problem_unit(db, p)
    db.commit()
    ensure_discover_units(db)
    from .programme import ensure_concept_call
    ensure_concept_call(db)
    from .tools import ensure_workshop
    ensure_workshop(db)
    from .programme import sweep_searches
    out["searches_finished"] = sweep_searches(db)
    db.commit()
    from .pipelines import ensure_crosschecks
    out["crosschecks"] = ensure_crosschecks(db)
    from .seats import reconcile
    out["seats"] = reconcile(db, now)
    from .calibration import grade_due
    out["calibration_graded"] = grade_due(db)
    db.commit()
    return out


LAST_RUN = "maintenance_last"


def _run() -> None:
    """One pass, in whichever server process gets the lock; skipped if another process ran one just now."""
    import time

    from .db import engine
    from .models import Setting
    from .runlock import try_maintenance_lock
    with try_maintenance_lock(config.settings.data_dir, engine()) as mine:
        if not mine:
            return
        with session_scope() as db:
            last = db.get(Setting, LAST_RUN)
            if last is not None and time.time() - float(last.value or 0) < config.settings.maintenance_interval_s / 2:
                return
            run_once(db)
            if last is None:
                db.add(Setting(key=LAST_RUN, value=time.time()))
            else:
                last.value = time.time()
            db.commit()


async def loop() -> None:
    while True:
        await asyncio.sleep(config.settings.maintenance_interval_s)
        try:
            await asyncio.to_thread(_run)   # off the event loop: requests keep being served meanwhile
        except Exception:  # pragma: no cover - logged, never fatal
            log.exception("maintenance failed")
