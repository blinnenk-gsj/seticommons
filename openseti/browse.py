"""Shared, bounded catalogue lookup for people and agents.

The predicates operate on SQL expressions so the library can rank and page
matches before loading paper records. A pasted source URL is never fetched.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from urllib.parse import unquote

from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.orm import Session

from . import studies
from .models import Paper, PaperRelation, Problem, utcnow

_SOURCE_PREFIX = re.compile(
    r"^(?:https?://(?:www\.)?(?:(?:dx\.)?doi\.org/|arxiv\.org/(?:abs|pdf)/)|doi:\s*|arxiv:\s*)", re.I)


def normalise(q: str | None) -> str:
    text = unicodedata.normalize("NFC", (q or "")[:320]).replace("\x00", "")
    text = " ".join(text.split())
    if _SOURCE_PREFIX.match(text):
        text = _SOURCE_PREFIX.sub("", text, count=1)
        text = unquote(text.split("?", 1)[0].split("#", 1)[0]).replace("\x00", "")
    if re.fullmatch(r"(?:[\w.-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?", text, re.I):
        text = re.sub(r"(?:v\d+)?(?:\.pdf)?$", "", text, flags=re.I)
    return text.strip()[:240]


def _words(text: str) -> list[str]:
    # A long quotation is still searchable. The tail stays a literal phrase.
    return list(dict.fromkeys(text.split(maxsplit=7)))


def _literal(column, token):
    return column.icontains(token, autoescape=True)


def paper_query(stmt, q: str):
    fields = (Paper.id, Paper.title, Paper.doi, Paper.bibcode, Paper.arxiv, Paper.openalex,
              Paper.venue, cast(Paper.authors, String), cast(Paper.year, String), Paper.summary)
    for term in _words(q):
        stmt = stmt.where(or_(*(_literal(c, term) for c in fields)))
    return stmt


def rank_papers(q: str) -> list:
    if not q:
        return []
    exact = or_(*(func.lower(col) == q.lower() for col in
                  (Paper.id, Paper.doi, Paper.arxiv, Paper.bibcode, Paper.openalex)))
    return [case((exact, 0), (_literal(Paper.title, q), 1), else_=2)]


def open_references(db: Session) -> Counter:
    """One vote per question or audit. Generated star tasks inherit references."""
    from .targets import NOT_TARGET
    counts = Counter()
    rows = db.execute(select(Problem.references, Problem.target_paper_id).where(
        Problem.status == "open", NOT_TARGET, Problem.kind.notin_(("concept", "tooling"))))
    for refs, audit in rows:
        counts.update({r for r in [*(refs or []), audit] if isinstance(r, str) and r})
    return counts


def research_priority(refs: Counter) -> list:
    """Prefer work used by current questions, then observing studies a reader can inspect."""
    return [
        case((Paper.year > utcnow().year, 1), else_=0),
        case((Paper.id.in_(list(refs)), 0), (Paper.kind.in_(("survey", "detection-claim")), 1), else_=2),
        case((Paper.arxiv.isnot(None) & (Paper.arxiv != ""), 0), else_=1),
    ]


def question_query(stmt, q: str, stage: str | None = None):
    if stage in studies.STAGES:
        stmt = stmt.where(Problem.id.in_(studies.ids(stage)))
    elif stage == "study":
        stmt = stmt.where(Problem.id.in_(studies.ids()))
    fields = (Problem.id, Problem.title, Problem.statement, Problem.done_when,
              cast(Problem.tags, String), cast(Problem.references, String))
    for term in _words(q):
        stmt = stmt.where(or_(*(_literal(c, term) for c in fields)))
    return stmt


def source_counts(db: Session) -> dict[str, int]:
    """Keep supporting studies and commentary separate, even if no kind is recorded."""
    counts = {"research": 0, "context": 0, "commentary": 0}
    rows = db.execute(select(Paper.context, Paper.kind, func.count()).where(
        Paper.status == "verified").group_by(Paper.context, Paper.kind))
    for context, kind, n in rows:
        counts["context" if context else "commentary" if kind == "commentary" else "research"] += n
    return counts


def citation_counts(db: Session, ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    return dict(db.execute(select(PaperRelation.target_id, func.count()).where(
        PaperRelation.target_id.in_(ids), PaperRelation.status == "accepted",
        PaperRelation.type == "cites").group_by(PaperRelation.target_id)).all())


def related_questions(db: Session, pid: str, statuses=None, *, include_targets=False):
    """Shortlist by ID in SQL and check actual list membership before display."""
    from .models import HIDDEN_PROBLEM_STATUSES
    from .targets import NOT_TARGET
    stmt = select(Problem).where(
        Problem.status.notin_(("rejected", *HIDDEN_PROBLEM_STATUSES)),
        or_(Problem.target_paper_id == pid, _literal(cast(Problem.references, String), pid)))
    if not include_targets:
        stmt = stmt.where(NOT_TARGET)
    if statuses:
        stmt = stmt.where(Problem.status.in_(statuses))
    return [p for p in db.scalars(stmt.order_by(Problem.title))
            if pid in (p.references or []) or p.target_paper_id == pid]
