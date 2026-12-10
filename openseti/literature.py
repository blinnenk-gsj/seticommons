"""Literature map operations: ids, duplicates, verification."""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import resolver
from .models import AREAS, PAPER_KINDS, Paper, utcnow
from .text import norm_arxiv, norm_doi, norm_title, title_similarity
from .units import ensure_extract_unit, ensure_link_unit

_STOP = {"the", "a", "an", "on", "of", "in", "for", "and", "to", "with", "from", "at", "by", "is", "are", "as",
         "toward", "towards", "new", "using", "via"}


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def make_paper_id(db: Session, authors: list[str] | None, year: int | None, title: str) -> str:
    last = "anon"
    if authors:
        first = authors[0]
        last = first.split(",")[0] if "," in first else first.split()[-1] if first.split() else "anon"
    last = re.sub(r"[^a-z]", "", _ascii(last).lower()) or "anon"
    words = [w for w in re.findall(r"[a-z]+", _ascii(title).lower()) if w not in _STOP]
    word = words[0] if words else "paper"
    base = f"{last}{year or ''}{word}"[:70]
    pid, n = base, 2
    while db.get(Paper, pid) is not None:
        pid = f"{base}{n}"
        n += 1
    return pid


def find_duplicate(db: Session, doi: str | None, arxiv: str | None, title: str) -> Paper | None:
    d, a = norm_doi(doi), norm_arxiv(arxiv)
    conds = []
    if d:
        conds.append(func.lower(Paper.doi) == d)
    if a:
        conds.append(Paper.arxiv == a)
    if conds:
        hit = db.scalar(select(Paper).where(or_(*conds), Paper.status != "rejected"))
        if hit:
            return hit
    nt = norm_title(title)
    if not nt:
        return None
    words = nt.split()
    probe = max(words, key=len) if words else nt
    for p in db.scalars(select(Paper).where(Paper.title.ilike(f"%{probe}%"), Paper.status != "rejected")):
        if title_similarity(p.title, title) >= 0.92:
            return p
    return None


def clean_paper_input(d: dict) -> dict:
    """Validate and normalise a paper proposed by a contributor. Raises ValueError."""
    title = (d.get("title") or "").strip()
    if len(title) < 8 or len(title) > 400:
        raise ValueError("title must be 8-400 characters")
    authors = d.get("authors") or []
    if not isinstance(authors, list) or not authors or not all(isinstance(a, str) and 0 < len(a) < 120 for a in authors):
        raise ValueError("authors must be a non-empty list of names")
    year = d.get("year")
    if year is not None and (not isinstance(year, int) or not 1900 <= year <= utcnow().year + 1):
        raise ValueError("year must be an integer year")
    areas = [a for a in (d.get("areas") or []) if a in AREAS]
    if not areas:
        raise ValueError(f"areas must include at least one of {sorted(AREAS)}")
    kind = d.get("kind")
    if kind is not None and kind not in PAPER_KINDS:
        raise ValueError(f"kind must be one of {PAPER_KINDS}")
    doi, arxiv = norm_doi(d.get("doi")), norm_arxiv(d.get("arxiv"))
    url = (d.get("url") or None)
    if url and not re.match(r"^https?://", url):
        raise ValueError("url must start with http(s)://")
    if not (doi or arxiv or url):
        raise ValueError("give at least one of doi, arxiv or url")
    summary = (d.get("summary") or "").strip()
    if len(summary) > 1500:
        raise ValueError("summary is limited to 1500 characters")
    return {"title": title, "authors": authors[:8], "year": year, "areas": areas[:3], "kind": kind,
            "doi": doi, "arxiv": arxiv, "url": url, "summary": summary or None,
            "venue": (d.get("venue") or None)}


def add_candidate(db: Session, data: dict, added_by=None, points: int = 0) -> tuple[Paper, str]:
    """Insert a contributor-proposed paper and try to verify it. Returns (paper, check_status).

    Points are held for the proposer and become final only if the paper is verified."""
    p = Paper(id=make_paper_id(db, data["authors"], data["year"], data["title"]), status="candidate",
              fields_source="contributor", fields_confirmed=False,
              added_by_id=added_by.id if added_by is not None else None, **data)
    db.add(p)
    db.flush()
    if added_by is not None and points:
        from .credit import hold
        hold(db, added_by, points, "discover", f"paper:{p.id}")
    status, meta = resolver.check(p.doi, p.arxiv, p.title)
    if status == "confirmed":
        mark_verified(db, p, meta)
    else:
        ensure_link_unit(db, p)
    return p, status


def mark_verified(db: Session, p: Paper, meta: dict | None, via: str | None = None) -> None:
    p.status = "verified"
    p.verified_by = via or (meta or {}).get("via") or "consensus"
    if meta:
        if not p.year and meta.get("year"):
            p.year = meta["year"]
        if not p.venue and meta.get("venue"):
            p.venue = meta["venue"]
        if meta.get("via") == "crossref" and not p.doi:
            p.doi = meta.get("identifier")
        if meta.get("via") == "arxiv" and not p.arxiv:
            p.arxiv = meta.get("identifier")
    db.flush()
    ensure_extract_unit(db, p)
    from .credit import settle
    settle(db, f"paper:{p.id}", None, True)


def reject_paper(db: Session, p: Paper) -> None:
    p.status = "rejected"
    from .credit import settle
    settle(db, f"paper:{p.id}", None, False)
