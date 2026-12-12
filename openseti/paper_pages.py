"""Request-local read models for the public library and paper pages."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import String, cast, literal, or_, select, union_all
from sqlalchemy.orm import Session, joinedload

from .models import Answer, Contributor, Idea, Paper, PaperRelation, Problem, Unit
from .targets import NOT_TARGET
from .visibility import public


def visible_paper(pid: str):
    """Candidate and rejected records carry a public status on their own detail pages."""
    return (Paper.id == pid) & Paper.status.in_(("verified", "candidate", "rejected"))


def links(db: Session, pid: str):
    """Both directions use their own indexed endpoint. Read just the neighbouring title."""
    def direction(outgoing):
        here, other = PaperRelation.source_id, PaperRelation.target_id
        if not outgoing:
            here, other = other, here
        return (select(PaperRelation.source_id, PaperRelation.target_id, PaperRelation.type,
                       PaperRelation.note, Paper.title, literal(outgoing).label("outgoing"))
                .join(Paper, Paper.id == other)
                .where(here == pid, PaperRelation.status == "accepted", Paper.status == "verified"))

    outgoing, incoming, titles = [], [], {}
    for row in db.execute(union_all(direction(True), direction(False))):
        (outgoing if row.outgoing else incoming).append(row)
        titles[row.target_id if row.outgoing else row.source_id] = row.title
    return outgoing, incoming, titles


def _mentions(column, pid):
    """A cheap shortlist only. Always check the decoded JSON for exact, case-sensitive membership."""
    # IDs containing characters escaped by JSON can have multiple valid serialisations.
    if not pid.isascii() or '"' in pid or "\\" in pid or not pid.isprintable():
        return True
    return cast(column, String).contains(pid, autoescape=True)


def _ideas(db: Session, pid: str):
    origins, followups = [], []
    query = select(Idea.id, Idea.name, Idea.origin, Idea.later).where(
        or_(_mentions(Idea.origin, pid), _mentions(Idea.later, pid)))
    for idea in db.execute(query):
        if pid in (idea.origin or []):
            origins.append(idea)
        if pid in (idea.later or []):
            followups.append(idea)
    return origins, followups


def _question_index():
    # SQLite can enumerate the non-target IDs using only the PK index. Avoid reading
    # the large bodies of every generated star task via the low-selectivity status index.
    return Problem.id.in_(select(Problem.id).where(NOT_TARGET))


def _related(db: Session, pid: str):
    stmt = select(Problem.id, Problem.title, Problem.kind, Problem.status,
                  Problem.references, Problem.target_paper_id).where(
        _question_index(), or_(Problem.target_paper_id == pid, _mentions(Problem.references, pid)))
    # Only a small fraction of the library has any linked questions. Resolve transitive
    # moderation holds when there are matches, never reuse a visibility decision between requests.
    matches = [q for q in db.execute(stmt.order_by(Problem.title))
               if q.status in ("open", "resolved", "proposed")
               and (q.target_paper_id == pid or pid in (q.references or []))]
    if not matches:
        return []
    blocked = public(db).problems
    return [q for q in matches if q.id not in blocked]


def open_references(db: Session) -> Counter:
    """Count each visible question once even when the target is also cited in references."""
    blocked = public(db).problems
    counts = Counter()
    for q in db.execute(select(Problem.id, Problem.status, Problem.kind, Problem.references,
                               Problem.target_paper_id).where(_question_index())):
        if q.status == "open" and q.kind not in ("concept", "tooling") and q.id not in blocked:
            counts.update({r for r in [*(q.references or []), q.target_paper_id] if isinstance(r, str) and r})
    return counts


def _readings(db: Session, pid: str):
    # Use the newest round even when it has no agreed answers yet. Membership and
    # author attribution come from the database, never from a reader's submitted JSON.
    latest = (select(Unit.id).where(Unit.kind == "frontier", Unit.ref == pid)
              .order_by(Unit.id.desc()).limit(1).scalar_subquery())
    agreed = (select(Answer.payload, Contributor.handle, Contributor.github_login)
              .join(Answer.contributor).where(Answer.unit_id == latest, Answer.agreed.is_(True))
              .order_by(Answer.id))
    return [{**(r.payload or {}), "by": r.github_login or r.handle} for r in db.execute(agreed)]


def detail(db: Session, pid: str) -> dict | None:
    p = db.scalar(select(Paper).where(visible_paper(pid)).options(
        joinedload(Paper.added_by).load_only(Contributor.handle, Contributor.github_login)))
    if p is None:
        return None
    outgoing, incoming, titles = links(db, pid)
    started, developed = _ideas(db, pid)
    return {"p": p, "out_rel": outgoing, "in_rel": incoming, "titles": titles,
            "probs": _related(db, pid), "started": started, "developed": developed,
            "readings": _readings(db, pid)}
