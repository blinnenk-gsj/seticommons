"""Featured campaigns (seed/campaigns.yaml): one bounded investigation inside a hunt, with a brief a maintainer
approves before it goes live. The home page shows the first campaign; the desk can be pointed at one with
/desk/next?campaign=<id>."""
from __future__ import annotations

import re

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import Candidate, Search

BRIEF = [("surprising", "What observation would be surprising?"),
         ("imitator", "What ordinary process imitates it most closely?"),
         ("closest_prior", "Which existing study comes closest?"),
         ("discriminator", "Which available measurement tells them apart?"),
         ("decision", "What do we decide when this batch finishes?")]
LIVE_SEARCH = {"running", "vetting"}
_CACHE: dict = {"key": None, "items": []}
_REF = re.compile(r"\[\[([a-z0-9][a-z0-9-]*)\]\]")


def campaigns() -> list[dict]:
    f = config.settings.seed_dir / "campaigns.yaml"
    if not f.exists():
        return []
    key = (str(f), f.stat().st_mtime)
    if _CACHE["key"] != key:
        items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("campaigns") or []
        _CACHE.update(key=key, items=[x for x in items if isinstance(x, dict) and x.get("id") and x.get("hunt")])
    return _CACHE["items"]


def get(cid: str) -> dict | None:
    return next((c for c in campaigns() if c["id"] == cid), None)


def featured() -> dict | None:
    """The campaign the home page shows: the first live one, else the first draft."""
    cs = [c for c in campaigns() if c.get("status") in ("live", "draft")]
    return next((c for c in cs if c.get("status") == "live"), cs[0] if cs else None)


def brief_rows(c: dict) -> list[dict]:
    b = c.get("brief") or {}
    return [{"q": q, "a": b.get(k) or ""} for k, q in BRIEF]


def complete(c: dict) -> bool:
    return all((c.get("brief") or {}).get(k) for k, _ in BRIEF)


def search_of(db: Session, c: dict) -> Search | None:
    return db.get(Search, c["search"]) if c.get("search") else None


def cases(db: Session, c: dict, limit: int = 50) -> list[Candidate]:
    s = search_of(db, c)
    if s is None:
        return []
    return list(db.scalars(select(Candidate).where(Candidate.search_id == s.id)
                           .order_by(Candidate.verdict.is_(None).desc(), Candidate.idx).limit(limit)))


def desk_target(db: Session, cid: str) -> dict | None:
    """What /desk/next?campaign=<id> means: the campaign's search when it is live, else its hunt.
    None for an unknown campaign or one that is not live."""
    c = get(cid)
    if c is None or c.get("status") != "live":
        return None
    s = search_of(db, c)
    if s is not None and s.status in LIVE_SEARCH:
        return {"search_id": s.id}
    return {"channel": c["hunt"]}
