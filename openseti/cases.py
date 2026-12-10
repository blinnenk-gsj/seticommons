"""Case pages: the full public record of one candidate, from the shard that flagged it through each vetter's
checks to how it closed or what observation it still needs. The vetter's answer stays hidden while the candidate is
still being vetted, so a spot-audit vetter cannot read it."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Answer, Candidate, Problem, Search, Unit

STATE_TEXT = {
    "artefact": "Closed: explained as an instrumental or data-processing effect",
    "known-astrophysical": "Closed: explained by a known natural source",
    "unexplained": "Unresolved: neither the search nor an independent vetter could explain it; in follow-up and human review",
    "no-consensus": "Vetters disagreed: waiting for a maintainer",
    None: "Being vetted",
}


def _vet_unit(db: Session, sid: str, idx: int) -> Unit | None:
    for u in db.scalars(select(Unit).where(Unit.kind == "vet", Unit.ref.like(f"{sid}#vet%"))):
        p = u.payload or {}
        if not p.get("calibration") and p.get("index") == idx:
            return u
    return None


def case_record(db: Session, sid: str, idx: int) -> dict | None:
    s = db.get(Search, sid)
    if s is None or s.status == "draft":
        return None
    cand_row = db.scalar(select(Candidate).where(Candidate.search_id == sid, Candidate.idx == idx))
    u = _vet_unit(db, sid, idx)
    if cand_row is None and u is None:
        return None
    fields = dict((u.payload or {}).get("candidate") or {}) if u else {}
    shard_key = fields.get("shard") or (cand_row.shard if cand_row else None)
    computed = []
    if shard_key:
        su = db.scalar(select(Unit).where(Unit.kind == "shard", Unit.ref == f"{sid}#{shard_key}"))
        if su is not None:
            computed = [a.contributor for a in db.scalars(select(Answer).where(Answer.unit_id == su.id)
                                                          .order_by(Answer.id)) if a.agreed is not False]
    sealed = u is None or u.status == "open"
    vets = []
    verdict = cand_row.verdict if cand_row else None
    if u is not None and not sealed:
        r = u.result or {}
        verdict = verdict or (r.get("verdict") if r.get("status") == "consensus" else "no-consensus")
        for a in db.scalars(select(Answer).where(Answer.unit_id == u.id).order_by(Answer.id)):
            p = a.payload or {}
            vets.append({"who": a.contributor, "model": a.model, "verdict": p.get("verdict"),
                         "identified_as": p.get("identified_as"), "checks": p.get("checks") or [],
                         "urls": p.get("evidence_urls") or [], "notes": p.get("notes") or "",
                         "decisive": bool(a.agreed) and p.get("verdict") in ("artefact", "known-astrophysical"),
                         "agreed": a.agreed})
    followup = db.get(Problem, f"followup-{s.id}"[:90] + f"-{idx}")
    from .models import Unresolved
    from .vetting import HUMAN_TEXT
    unresolved = db.scalar(select(Unresolved).where(Unresolved.search_id == sid, Unresolved.idx == idx).limit(1))
    if unresolved is not None and followup is not None and followup.status == "held":
        unresolved = None   # held by the maintainers' candidate hold: not public yet
    from .candidates import earlier_flags
    earlier = earlier_flags(db, s, fields) if fields else []
    title = str(fields.get("id") or (cand_row.cand_id if cand_row else f"#{idx}"))
    return {"s": s, "idx": idx, "title": title, "fields": fields, "row": cand_row, "computed": computed,
            "sealed": sealed, "vets": vets, "verdict": verdict, "state": STATE_TEXT.get(verdict, verdict),
            "followup": followup, "earlier": earlier, "unresolved": unresolved,
            "human_text": HUMAN_TEXT.get(unresolved.human_status, "") if unresolved is not None else ""}
