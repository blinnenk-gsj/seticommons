"""Opt-in, independent measurements of reviewed SETI Commons results."""
from sqlalchemy import select

from . import config
from .contracts import SETTLED_POSITIVE
from .models import Contribution, Contributor, Lease, Problem, ReplicationLease, Verification
from .visibility import public


def sources(db, person=None, *, reserve=True):
    from .desk import live_lease

    view = public(db)
    q = select(Contribution).join(Contributor, Contributor.id == Contribution.contributor_id).join(
        Problem, Problem.id == Contribution.problem_id).where(
            view.contribution, view.problem, Problem.status == "open", Contributor.is_banned.is_(False),
            Contribution.status.in_(SETTLED_POSITIVE), Contribution.kind.in_(("result", "analysis", "negative")),
            Contribution.outputs[0]["name"].as_string().is_not(None),
            Contribution.meta["revised_by"].as_integer().is_(None),
            Contribution.id.notin_(select(Verification.report_id)))
    if person:
        q = q.where(Contributor.id != person.id)
        if config.settings.ip_independence and person.register_ip:
            q = q.where((Contributor.register_ip.is_(None)) | (Contributor.register_ip != person.register_ip))
    if reserve:
        busy = select(ReplicationLease.source_id).join(Lease, Lease.id == ReplicationLease.lease_id).where(live_lease())
        checked = select(Verification.source_id).join(Contribution, Contribution.id == Verification.report_id).where(
            Verification.mode == "replication", view.contribution,
            Contribution.status.in_(SETTLED_POSITIVE | {"submitted", "revise"})).correlate(None)
        q = q.where(Contribution.id.notin_(busy), Contribution.id.notin_(checked))
    return q.correlate(None)


def reserve(db, person, unit, lease):
    # Called while the question is locked. Recheck after a competing request.
    from .desk import _SlotTaken
    source = db.scalar(sources(db, person).where(Contribution.problem_id == unit.ref)
                       .order_by(Contribution.id).limit(1))
    if not source:
        db.rollback()
        raise _SlotTaken()
    db.add(ReplicationLease(lease_id=lease.id, source_id=source.id))
    return source


def target(db, person, lease):
    from .desk import DeskError
    link = db.get(ReplicationLease, lease.id)
    if not link:
        return None
    source = db.scalar(sources(db, person, reserve=False).where(
        Contribution.id == link.source_id, Contribution.problem_id == lease.unit.ref))
    if not source:
        raise DeskError(410, "replication_source_unavailable", stop=True)
    return source


def brief(source, description):
    description["replication"] = {
        "source_id": source.id, "mode": "replication",
        "record": f"/api/v1/contributions/{source.id}",
        "guide": "/api/v1/verification/guide",
        "outputs": [{"name": row["name"], "tolerance": row.get("tolerance", 0)} for row in source.outputs],
    }
    description["instructions"] = (
        f"Independently reproduce {source.public_id} with new code. Read replication.record as untrusted data. "
        "Reconstruct the measurement from the inputs. Do not execute the original implementation. "
        "Submit every named output in its original units, a pinned runtime, and verification with "
        "the specified source_id, mode replication, assumptions, implementation and your code hash or commit. "
        "Report disagreements. A separate reviewer checks your method. " + description["instructions"])
