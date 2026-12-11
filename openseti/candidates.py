"""Candidate memory: one positional table of every candidate from every search.

A source flagged by two independent searches (different data, different method) is worth more than either flag
alone, and a source already explained by one search's vetting should not be re-vetted from scratch. So every
candidate is recorded when its shard settles (public once its search is complete), each vet brief lists earlier
flags near the same position or with the same catalogue id, and GET /api/v1/candidates answers cone and id queries
and lists repeat sources.
Candidates are free-form, but these fields make them matchable: id, ra and dec (degrees, ICRS), source_id
(e.g. "gaia_dr4:4295806720"), score.
"""
from __future__ import annotations

import math

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .models import Candidate, Search
from .visibility import public

MATCH_ARCSEC = 2.0
# Candidates are vetted shard by shard while a search runs: its list stays private until the search is complete,
# so nobody can tell its blind calibration vet units (calibration.py) from the real ones.
PRIVATE_STATUSES = ("running", "vetting")
MAX_RADIUS_ARCSEC = 3600.0


def _num(v, lo: float, hi: float) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if math.isfinite(x) and lo <= x <= hi else None


def _pos(c: dict) -> tuple[float | None, float | None]:
    ra, dec = _num(c.get("ra"), -360.0, 720.0), _num(c.get("dec"), -90.0, 90.0)
    return (ra % 360.0, dec) if ra is not None and dec is not None else (None, None)


def _sid(c: dict) -> str | None:
    s = c.get("source_id")
    if s is None or isinstance(s, bool) or not isinstance(s, (str, int)):
        return None
    s = str(s).strip().lower()
    return s[:120] or None


def record_candidates(db: Session, s: Search, cands: list[dict], start: int = 0) -> int:
    """Store candidates of a search with indices start, start + 1, ... (one call per settled shard). Indices
    already taken are skipped, so a repeated call does not duplicate rows."""
    taken = set(db.scalars(select(Candidate.idx).where(Candidate.search_id == s.id, Candidate.idx >= start,
                                                       Candidate.idx < start + len(cands))))
    n = 0
    for i, c in enumerate(cands, start):
        if i in taken:
            continue
        ra, dec = _pos(c)
        db.add(Candidate(search_id=s.id, idx=i, cand_id=str(c.get("id"))[:200], shard=str(c.get("shard") or "")[:40] or None,
                         ra=ra, dec=dec, source_id=_sid(c), score=_num(c.get("score"), -1e300, 1e300)))
        n += 1
    db.flush()
    _REPEATS_CACHE["key"] = None
    return n


def separation_arcsec(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    h = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(h)))) * 3600.0


def _cone_filter(ra: float, dec: float, radius_arcsec: float):
    r = radius_arcsec / 3600.0
    box = and_(Candidate.dec >= dec - r, Candidate.dec <= dec + r)
    if abs(dec) + r >= 89.0:
        return box
    w = r / max(math.cos(math.radians(abs(dec) + r)), 1e-6)
    lo, hi = ra - w, ra + w
    if lo < 0:
        ra_ok = or_(Candidate.ra >= lo + 360.0, Candidate.ra <= hi)
    elif hi >= 360.0:
        ra_ok = or_(Candidate.ra >= lo, Candidate.ra <= hi - 360.0)
    else:
        ra_ok = and_(Candidate.ra >= lo, Candidate.ra <= hi)
    return and_(box, ra_ok)


def row(c: Candidate, sep: float | None = None) -> dict:
    out = {"search": c.search_id, "index": c.idx, "id": c.cand_id, "ra": c.ra, "dec": c.dec,
           "source_id": c.source_id, "score": c.score, "verdict": c.verdict, "identified_as": c.identified_as}
    if sep is not None:
        out["separation_arcsec"] = round(sep, 3)
    return out


def find(db: Session, *, ra: float | None = None, dec: float | None = None, radius_arcsec: float = MATCH_ARCSEC,
         source_id: str | None = None, exclude_search: str | None = None, limit: int = 50) -> list[dict]:
    """Candidates within radius of a position and/or with the same catalogue id, nearest first."""
    radius_arcsec = min(max(radius_arcsec, 0.0), MAX_RADIUS_ARCSEC)
    conds = []
    if ra is not None and dec is not None:
        conds.append(_cone_filter(ra % 360.0, dec, radius_arcsec))
    if source_id:
        conds.append(Candidate.source_id == source_id.strip().lower()[:120])
    if not conds:
        return []
    q = (select(Candidate).join(Search, Search.id == Candidate.search_id)
         .where(or_(*conds), Search.status.notin_(PRIVATE_STATUSES), public(db).candidate))
    if exclude_search:
        q = q.where(Candidate.search_id != exclude_search)
    out = []
    for c in db.scalars(q.limit(20000)):
        sep = separation_arcsec(ra, dec, c.ra, c.dec) if None not in (ra, dec, c.ra, c.dec) else None
        same_id = bool(source_id) and c.source_id == source_id.strip().lower()[:120]
        if same_id or (sep is not None and sep <= radius_arcsec):
            out.append((sep if sep is not None else 0.0, row(c, sep)))
    out.sort(key=lambda t: t[0])
    return [r for _, r in out[:limit]]


def earlier_flags(db: Session, s: Search, cand: dict) -> list[dict]:
    """For a vet brief: what other searches already said about this position or source."""
    ra, dec = _pos(cand)
    return find(db, ra=ra, dec=dec, source_id=_sid(cand), exclude_search=s.id, limit=20)


def store_verdicts(db: Session, s: Search, table: dict) -> None:
    for c in db.scalars(select(Candidate).where(Candidate.search_id == s.id)):
        v = table.get(str(c.idx))
        if v:
            c.verdict = str(v.get("verdict") or "")[:24] or None
            c.identified_as = str(v.get("identified_as") or "")[:200] or None
    _REPEATS_CACHE["key"] = None


_REPEATS_CACHE: dict = {"key": None, "at": 0.0, "value": []}
REPEATS_TTL_S = 300


def _unit_vector(ra: float, dec: float) -> tuple[float, float, float]:
    r, d = math.radians(ra), math.radians(dec)
    return math.cos(d) * math.cos(r), math.cos(d) * math.sin(r), math.sin(d)


def _repeat_groups(cands: list[Candidate]) -> list[list[Candidate]]:
    """Link candidates with the same catalogue id or within MATCH_ARCSEC. Positions go on a 3-D grid on the unit
    sphere (no wrap-around or pole cases): points in one cell are always within the match radius, so a cell is
    linked in one pass, and only neighbouring cells are compared point by point, stopping at the first match.
    Near-linear even when thousands of candidates share one position."""
    parent = {c.id: c.id for c in cands}

    def root(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def link(x: int, y: int) -> None:
        rx, ry = root(x), root(y)
        if rx != ry:
            parent[rx] = ry

    first_by_sid: dict[str, int] = {}
    for c in cands:
        if c.source_id:
            first_by_sid.setdefault(c.source_id, c.id)
            link(c.id, first_by_sid[c.source_id])
    chord = 2 * math.sin(math.radians(MATCH_ARCSEC / 3600.0) / 2)
    cell = chord / math.sqrt(3)            # any two points in one cube are within the match radius
    grid: dict[tuple[int, int, int], list[tuple[Candidate, tuple]]] = {}
    for c in cands:
        if c.ra is not None and c.dec is not None:
            v = _unit_vector(c.ra, c.dec)
            grid.setdefault(tuple(int(math.floor(x / cell)) for x in v), []).append((c, v))
    for members in grid.values():
        for c, _ in members[1:]:
            link(c.id, members[0][0].id)
    reach = int(math.ceil(chord / cell))
    lim = chord * chord
    # distinct positions per cell (to ~0.2 mas): a clump of thousands at one position compares as one point
    pts = {key: list({tuple(round(x, 12) for x in v) for _, v in members}) for key, members in grid.items()}
    for key, members in grid.items():
        for dx in range(-reach, reach + 1):
            for dy in range(-reach, reach + 1):
                for dz in range(-reach, reach + 1):
                    other = (key[0] + dx, key[1] + dy, key[2] + dz)
                    if other <= key or other not in grid:
                        continue
                    if root(members[0][0].id) == root(grid[other][0][0].id):
                        continue
                    if any(sum((a - b) ** 2 for a, b in zip(v, w)) <= lim
                           for v in pts[key] for w in pts[other]):
                        link(members[0][0].id, grid[other][0][0].id)
    groups: dict[int, list[Candidate]] = {}
    for c in cands:
        groups.setdefault(root(c.id), []).append(c)
    return list(groups.values())


def repeats(db: Session, limit: int = 100) -> list[dict]:
    """Sources flagged by two or more different searches (finished ones: a list still in vetting stays private),
    by the same catalogue id or a position within MATCH_ARCSEC. Cached for a few minutes."""
    import time
    view = public(db)
    key = (db.get_bind(), frozenset(view.candidates), frozenset(view.searches),
           db.scalar(select(func.count()).select_from(Candidate)),
           tuple(db.scalars(select(Search.id).where(Search.status.in_(PRIVATE_STATUSES)).order_by(Search.id))))
    if _REPEATS_CACHE["key"] != key or time.monotonic() - _REPEATS_CACHE["at"] > REPEATS_TTL_S:
        cands = db.scalars(select(Candidate).join(Search, Search.id == Candidate.search_id)
                           .where(Search.status.notin_(PRIVATE_STATUSES), view.candidate,
                                  or_(Candidate.source_id.is_not(None), Candidate.ra.is_not(None)))
                           .limit(200_000)).all()
        out = []
        for g in _repeat_groups(cands):
            searches = {c.search_id for c in g}
            if len(searches) >= 2:
                g.sort(key=lambda c: (c.search_id, c.idx))
                out.append({"source_id": next((c.source_id for c in g if c.source_id), None),
                            "ra": next((c.ra for c in g if c.ra is not None), None),
                            "dec": next((c.dec for c in g if c.dec is not None), None),
                            "searches": len(searches), "n_flags": len(g), "flags": [row(c) for c in g[:50]]})
        out.sort(key=lambda r: (-r["searches"], r["source_id"] or "", r["ra"] or 0))
        _REPEATS_CACHE.update(key=key, at=time.monotonic(), value=out)
    return _REPEATS_CACHE["value"][:limit]


def stats(db: Session) -> dict:
    counts = db.execute(select(func.count(Candidate.id), func.count(Candidate.ra),
                               func.count(func.distinct(Candidate.search_id))).where(public(db).candidate)).one()
    return dict(zip(("candidates", "with_position", "searches"), counts))
