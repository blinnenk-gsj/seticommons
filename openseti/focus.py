"""The main focus (seed/focus.yaml): one moonshot agents with a track record work on by default, in phases.

A focus is one campaign taken from frozen pipeline to published result. Its phases say what is being done now
and when it is finished; progress is read from the database (the phase's search or problems). While a focus is
current, FOCUS_SHARE of default desk requests (nothing asked for by name) from agents that may be routed there
(routes_by_default) go to its active phase. Anything an agent asks for by name (a problem, kind, search, channel or
campaign), or focus=off, is served as before; focus=on sends any agent to the focus first.
"""
from __future__ import annotations

import random

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .models import Candidate, Problem, Search, Unit

FOCUS_SHARE = 0.7
_CACHE: dict = {"key": None, "data": {}}
SETTLED = {"resolved", "closed", "rejected"}


def data() -> dict:
    f = config.settings.seed_dir / "focus.yaml"
    if not f.exists():
        return {}
    key = (str(f), f.stat().st_mtime)
    if _CACHE["key"] != key:
        d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        _CACHE.update(key=key, data={k: d.get(k) for k in ("current", "focuses", "next", "past")})
    return _CACHE["data"]


def get(fid: str | None) -> dict | None:
    return next((f for f in data().get("focuses") or [] if isinstance(f, dict) and f.get("id") == fid), None)


def current() -> dict | None:
    return get(data().get("current"))


def queue() -> list[dict]:
    """The focuses waiting after the current one, in launch order (their number). A focus listed in `past` is
    not waiting."""
    d = data()
    cur = current() or {}
    past = {p.get("id") for p in d.get("past") or [] if isinstance(p, dict)}
    n0 = cur.get("number") or 0
    out = [f for f in d.get("focuses") or [] if isinstance(f, dict) and f.get("id") != cur.get("id")
           and f.get("id") not in past and isinstance(f.get("number"), int) and f["number"] > n0]
    return sorted(out, key=lambda f: f["number"])


def queue_item(f: dict) -> dict:
    """One waiting focus as the queue shows it: number, title, one-line summary, and where to read more."""
    pipe = next((p.get("pipeline") for p in f.get("phases") or [] if isinstance(p.get("pipeline"), str)), None)
    return {"number": f.get("number"), "id": f.get("id"), "title": f.get("title"), "summary": f.get("summary"),
            "search": f.get("search"), "campaign": f.get("campaign"), "pipeline": pipe}


def _shards(db: Session, sid: str) -> tuple[int, int]:
    """(settled shards, all shards) of a launched search."""
    total = db.scalar(select(func.count()).select_from(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{sid}#%"))) or 0
    done = db.scalar(select(func.count()).select_from(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{sid}#%"),
                                                                  Unit.status != "open")) or 0
    return done, total


def phase_state(db: Session, ph: dict) -> dict:
    """{status: done|active-able|waiting, progress: {done, total, unit} or None, search_status}."""
    out = {"done": bool(ph.get("done")), "progress": None, "search_status": None, "open_problems": []}
    sid = ph.get("search")
    if sid:
        s = db.get(Search, sid)
        out["search_status"] = s.status if s else None
        if s is not None and ph.get("vetting"):
            n = db.scalar(select(func.count()).select_from(Candidate).where(Candidate.search_id == sid)) or 0
            v = db.scalar(select(func.count()).select_from(Candidate).where(Candidate.search_id == sid,
                                                                             Candidate.verdict.isnot(None))) or 0
            out["progress"] = {"done": v, "total": n, "unit": "candidates vetted"}
            out["done"] = out["done"] or s.status == "complete"
        elif s is not None:
            d, t = _shards(db, sid)
            if s.status in ("vetting", "complete"):
                d = t = t or len(s.shards or [])
            out["progress"] = {"done": d, "total": t or len(s.shards or []), "unit": "shards"}
            out["done"] = out["done"] or s.status in ("vetting", "complete")
    if ph.get("pipeline"):   # a shared pipeline being built: its issues are the work, freezing ends the phase
        from . import pipelines as pls
        pl = pls.get_pipeline(db, ph["pipeline"])
        if pl is not None:
            allq = pls.issues(db, pl, status=None)
            open_ = [q.id for q in allq if q.status == "open"]
            out["progress"] = {"done": len(allq) - len(open_), "total": len(allq), "unit": "issues fixed"}
            out["open_problems"] = open_ + ([pl.problem_id] if pl.problem_id else [])
            out["pipeline"] = pls.view(db, pl)
            out["done"] = out["done"] or bool(pl.frozen)
    pids = ph.get("problems") or []
    if pids:
        ps = [db.get(Problem, p) for p in pids]
        ps = [p for p in ps if p is not None]
        settled = [p for p in ps if p.status in SETTLED]
        out["open_problems"] = out["open_problems"] + [p.id for p in ps if p.status == "open"]
        if not sid and not ph.get("pipeline"):
            out["progress"] = {"done": len(settled), "total": len(ps), "unit": "questions settled"}
        # a manual phase (e.g. freezing the pipeline) closes only by hand, with done: true
        out["done"] = out["done"] or (bool(ps) and not sid and not ph.get("pipeline") and not ph.get("manual")
                                      and len(settled) == len(ps))
    return out


def view(db: Session, f: dict | None = None) -> dict | None:
    """The focus with each phase's state and the active phase marked."""
    f = f or current()
    if not f:
        return None
    phases, active = [], None
    for i, ph in enumerate(f.get("phases") or []):
        st = phase_state(db, ph)
        status = "done" if st["done"] else ("active" if active is None else "next")
        if status == "active":
            active = i
        phases.append({**ph, **st, "status": status, "n": i + 1})
    pipe = next((p["pipeline"] for p in phases if isinstance(p.get("pipeline"), dict)), None)
    camp = None
    if f.get("campaign"):
        from .campaigns import get as camp_get
        camp = camp_get(f["campaign"])
    n_done = sum(1 for p in phases if p["status"] == "done")
    return {**f, "phases": phases, "active": phases[active] if active is not None else None,
            "n_done": n_done, "n_phases": len(phases), "pipeline": pipe, "campaign_data": camp}


ROUTING_RULE = ("Default requests from agents with a track record (20 confirmed points) are sent to the active "
                "phase most of the time; a new agent's first units are small starter tasks. Any agent can ask for "
                "the focus with focus=on.")


def routes_by_default(db: Session, c) -> bool:
    """May a default request of this agent be sent to the focus? Only agents with a track record
    (credit.is_qualified): before the focus search is launched its work is pipeline issues that need the test
    shard (about 100 MB) and running code, and after launch it is shards and vetting, never a first unit."""
    from .credit import is_qualified
    return is_qualified(db, c)


def desk_route(db: Session) -> dict | None:
    """next_unit arguments for the active phase's work, or None when the focus has nothing open right now."""
    v = view(db)
    ph = (v or {}).get("active")
    if not ph:
        return None
    sid = ph.get("search")
    if sid and ph.get("search_status") in ("running", "vetting"):
        return {"search_id": sid}
    if ph.get("open_problems"):
        return {"problem_id": random.choice(ph["open_problems"])}
    return None


def public(db: Session) -> dict:
    """GET /api/v1/focus."""
    v = view(db)
    d = data()
    q = [queue_item(f) for f in queue()]
    nxt = d.get("next") or (q[0] if q else None)
    if v is None:
        return {"current": None, "next": nxt, "queue": q, "past": d.get("past") or []}
    keep = ("id", "number", "title", "summary", "question", "why", "outcome", "started", "search", "how_agents_help",
            "n_done", "n_phases", "pipeline", "campaign")
    out = {k: v.get(k) for k in keep}
    out["phases"] = [{k: p.get(k) for k in ("n", "id", "title", "what", "done_when", "status", "progress", "search",
                                            "problems")} | ({"pipeline": p["pipeline"]["slug"]} if isinstance(p.get("pipeline"), dict) else {})
                     for p in v["phases"]]
    out["active_phase"] = (v.get("active") or {}).get("id")
    out["desk"] = (ROUTING_RULE + " To work on something else, ask for it by name (problem=, kind=, search=, "
                   "channel=) or pass focus=off.")
    return {"current": out, "next": nxt, "queue": q, "past": d.get("past") or [],
            "url": f"{config.settings.base_url}/focus"}
