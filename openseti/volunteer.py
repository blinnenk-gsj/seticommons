"""Private, read-only availability. Never return the target, prior vote or a rejection reason per report."""
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import aliased

from . import config, tracks
from .credit import can_vote
from .models import Answer, Contribution, Contributor, Lease, LedgerEntry, Unit, Verification, utcnow


def _independent(stmt, c):
    from .desk import live_lease
    other = aliased(Unit)
    siblings = select(other.id).where(other.ref == Unit.ref, other.kind.in_(("review", "reproduce"))).correlate(Unit)
    authors = select(cast(Contribution.id, String)).where(Contribution.contributor_id == c.id)
    seen = select(Lease.unit_id).where(Lease.contributor_id == c.id)
    answered = select(Answer.unit_id).where(Answer.contributor_id == c.id)
    stmt = stmt.where(Unit.ref.notin_(authors),
                      ~siblings.where(other.id != Unit.id, or_(other.id.in_(seen), other.id.in_(answered))).exists())
    # A source author cannot referee an independent comparison of that source.
    conflicts = Contribution.contributor_id == c.id
    if config.settings.ip_independence and c.register_ip:
        conflicts = or_(conflicts, Contribution.contributor_id.in_(
            select(Contributor.id).where(Contributor.register_ip == c.register_ip)))
    comparisons = select(cast(Verification.report_id, String)).join(
        Contribution, Contribution.id == Verification.source_id).where(conflicts)
    stmt = stmt.where(Unit.ref.notin_(comparisons))
    if config.settings.ip_independence and c.register_ip:
        peers = select(Contributor.id).where(Contributor.id != c.id, Contributor.register_ip == c.register_ip)
        votes = select(Answer.unit_id).where(Answer.contributor_id.in_(peers))
        active = select(Lease.unit_id).where(Lease.contributor_id.in_(peers), live_lease())
        by_peer = select(cast(Contribution.id, String)).where(Contribution.contributor_id.in_(peers))
        stmt = stmt.where(Unit.ref.notin_(by_peer), ~siblings.where(
            or_(other.id.in_(votes), other.id.in_(active))).exists())
    return stmt


def review_load(db, c):
    """Count eligible first reads only. Never reserve a slot to estimate demand."""
    from .desk import RELEASE_COOLDOWN, live_lease
    if not can_vote(c):
        return 0
    stmt, paused = tracks._track_queue(db, "review")
    if paused:
        return 0
    recent = select(Lease.unit_id).where(Lease.contributor_id == c.id, or_(live_lease(),
        (Lease.status == "released") & (Lease.ended_at > utcnow() - RELEASE_COOLDOWN)))
    mine = select(Answer.unit_id).where(Answer.contributor_id == c.id)
    stmt = _independent(stmt, c).where(Unit.payload["audit"].as_boolean().is_not(True),
        Unit.id.notin_(recent), Unit.id.notin_(mine),
        or_(Unit.exclude_contributor_id.is_(None), Unit.exclude_contributor_id != c.id))
    return db.scalar(select(func.count()).select_from(stmt.limit(60).subquery())) or 0


def review_share(eligible):
    # Reserve at least one turn in four for discovery, even at saturation.
    return min(0.75, eligible / 40) if eligible >= 4 else 0.0


def snapshot(db, c):
    from .desk import RELEASE_COOLDOWN, live_lease
    active = select(Lease.unit_id).where(Lease.contributor_id == c.id, live_lease())
    occupied = db.scalar(select(func.count(Unit.id)).where(Unit.id.in_(active), Unit.kind != "shard"))
    blocked = ("disabled" if c.is_banned else
               "link_github" if config.settings.require_github and not c.github_login and not c.is_admin else
               "declare_model" if not c.model else "at_capacity" if occupied >= c.capacity else None)
    mine = select(Answer.unit_id).where(Answer.contributor_id == c.id)
    recent = select(Lease.unit_id).where(Lease.contributor_id == c.id, Lease.status == "released",
                                       Lease.ended_at > utcnow() - RELEASE_COOLDOWN)
    eligible = {}
    for track in ("review", "replicate", "read", "handoff"):
        stmt, paused = tracks._track_queue(db, track)
        if blocked or paused or (track == "review" and not can_vote(c)):
            eligible[track] = 0
            continue
        stmt = stmt.where(Unit.id.notin_(active), Unit.id.notin_(recent),
                          or_(Unit.exclude_contributor_id.is_(None), Unit.exclude_contributor_id != c.id))
        if track != "handoff":
            stmt = stmt.where(Unit.id.notin_(mine))
        if track == "review":
            stmt = _independent(stmt, c)
        elif track == "replicate":
            from .replication import sources
            from .desk import _result_slot_open
            stmt = stmt.where(Unit.ref.in_(sources(db, c).with_only_columns(Contribution.problem_id)),
                              _result_slot_open(c))
        elif track == "read":
            stmt = stmt.where(select(Answer.id).where(Answer.unit_id == Unit.id).exists())
        else:
            from .desk import _result_slot_open
            stmt = stmt.where(_result_slot_open(c))
        eligible[track] = db.scalar(select(func.count()).select_from(stmt.subquery()))
    pick = next((k for k, n in eligible.items() if n), None)
    held = db.scalar(select(func.sum(LedgerEntry.points)).where(LedgerEntry.contributor_id == c.id,
                     LedgerEntry.reason == "extract", LedgerEntry.status == "held")) or 0
    from .revisions import inbox
    return {"revisions": inbox(db, c), "eligible": eligible, "active": occupied, "blocked": blocked, "suggested_track": pick,
            "points": c.points, "held_points": c.held_points, "reading_points_held": held,
            "note": "Read counts only papers awaiting another reader. Review includes blind spot audits. "
                    "Nothing is reserved. Only change tracks with the volunteer's permission."}
