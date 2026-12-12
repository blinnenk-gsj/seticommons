"""Discovery channels (docs/DISCOVERY.md): a few concrete hunts that the site and the desk are organised around.

seed/channels.yaml names each channel, its hunt, its data, its ordered next moves and the questions in it. Searches
belong to the channel of the question they were launched from; follow-up and write-up questions opened by a search
belong to the same channel. Everything here is computed from the database, never stored, so the numbers cannot drift.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .models import Contribution, Lease, Problem, Search, Unit, utcnow
from .visibility import public

_CACHE: dict = {"key": None, "data": None}
ACTIVE_WINDOW = timedelta(minutes=20)


def _file() -> Path:
    return config.settings.seed_dir / "channels.yaml"


def load() -> dict:
    f = _file()
    if not f.exists():
        return {"channels": [], "background": [], "retire_candidates": []}
    m = (str(f), f.stat().st_mtime)
    if _CACHE["key"] != m:
        d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        chans = [c for c in d.get("channels") or [] if isinstance(c, dict) and c.get("id")]
        for c in chans:
            c["questions"] = [q for q in c.get("questions") or [] if isinstance(q, dict) and q.get("id")]
            c["_ids"] = [q["id"] for q in c["questions"]]
            c["_hooks"] = {q["id"]: q for q in c["questions"]}
        _CACHE.update(key=m, data={"channels": chans, "background": d.get("background") or [],
                                     "retire_candidates": d.get("retire_candidates") or []})
    return _CACHE["data"]


def channels() -> list[dict]:
    return load()["channels"]


ALIASES = {"dyson": "infrared", "waste-heat": "infrared"}


def get(cid: str) -> dict | None:
    cid = ALIASES.get(cid, cid)
    return next((c for c in channels() if c["id"] == cid), None)


def channel_of_problem(db: Session, pid: str | None, _depth: int = 0) -> str | None:
    if not pid or _depth > 3:
        return None
    for c in channels():
        if pid in c["_hooks"]:
            return c["id"]
    p = db.get(Problem, pid)
    if p is None:
        return None
    if p.parent_id:                       # a step split from a channel question
        return channel_of_problem(db, p.parent_id, _depth + 1)
    if pid.startswith("followup-C"):      # an unresolved candidate a contribution reported: its question
        from .models import Unresolved
        src = db.scalar(select(Unresolved.problem_id).where(Unresolved.followup_id == pid).limit(1))
        if src:
            return channel_of_problem(db, src, _depth + 1)
    for prefix in ("followup-", "synthesis-"):
        if pid.startswith(prefix):        # opened by a search: follow the search back to its question
            for s in db.scalars(select(Search)):
                if pid.startswith(prefix + s.id[: 90 - len(prefix)]):
                    return channel_of_problem(db, s.problem_id, _depth + 1)
    return None


def channel_of_unit(db: Session, u: Unit) -> str | None:
    if u.kind == "vet" and "contribution" in (u.payload or {}):   # a candidate a contribution reported
        from .models import Contribution
        co = db.get(Contribution, u.payload["contribution"])
        return channel_of_problem(db, co.problem_id) if co else None
    if u.kind in ("shard", "vet"):
        s = db.get(Search, u.ref.split("#", 1)[0])
        return channel_of_problem(db, s.problem_id) if s else None
    if u.kind == "problem":
        return channel_of_problem(db, u.ref)
    return None


def searches_of(db: Session, cid: str) -> list[Search]:
    c = get(cid)
    if c is None:
        return []
    return [s for s in db.scalars(select(Search).where(public(db).search, Search.status != "draft").order_by(Search.created_at))
            if channel_of_problem(db, s.problem_id) == cid]


def _search_numbers(db: Session, s: Search) -> dict:
    from .vetting import vetting_summary
    shards = len(s.shards or [])
    done = db.scalar(select(func.count()).select_from(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{s.id}#%"),
                                                                  Unit.status == "closed")) or 0
    res = s.result or {}
    vs = vetting_summary(s)
    n_cand = res.get("n_candidates", len(res.get("candidates") or []))
    vetted = sum(vs.values())
    return {"id": s.id, "title": s.title, "status": s.status, "problem": s.problem_id, "shards": shards,
            "shards_done": done if s.status == "running" else (shards if s.status in ("vetting", "complete") else done),
            "rows": res.get("n_input_rows", 0), "candidates": n_cand,
            "explained": vs.get("artefact", 0) + vs.get("known-astrophysical", 0),
            "unexplained": vs.get("unexplained", 0), "unvetted": max(0, n_cand - vetted) if s.status != "running" else 0,
            "limit": res.get("null_result_limit")}


def scoreboard(db: Session, cid: str) -> dict:
    c = get(cid)
    if c is None:
        return {}
    ids = set(c["_ids"])
    probs = {p.id: p for p in db.scalars(select(Problem).where(public(db).problem, Problem.id.in_(ids)))} if ids else {}
    srch = [_search_numbers(db, s) for s in searches_of(db, cid)]
    with_results = set(db.scalars(select(Contribution.problem_id).where(Contribution.problem_id.in_(ids),
                                                                        public(db).contribution))) if ids else set()
    now = utcnow()
    agents = set()
    for l in db.scalars(select(Lease).where(Lease.status == "active", Lease.last_beat >= now - ACTIVE_WINDOW)):
        if channel_of_unit(db, l.unit) == cid:
            agents.add(l.contributor_id)
    followups = [p for p in db.scalars(select(Problem).where(
        public(db).problem, Problem.id.like("followup-%"), Problem.status == "open"))
                 if channel_of_problem(db, p.id) == cid]
    shards = sum(x["shards"] for x in srch)
    done = sum(x["shards_done"] for x in srch)
    # The bar counts tasks of this hunt that have a result or are resolved, so one finished search
    # does not make the whole hunt look done.
    moved = len(with_results | {i for i, p in probs.items() if p.status == "resolved"}
                | {x["problem"] for x in srch if x["status"] == "complete" and x["problem"] in probs})
    return {
        "questions": len(probs), "open": sum(1 for p in probs.values() if p.status == "open"),
        "resolved": sum(1 for p in probs.values() if p.status == "resolved"),
        "with_results": len(with_results),
        "searches": srch, "searches_running": sum(1 for x in srch if x["status"] == "running"),
        "searches_finished": sum(1 for x in srch if x["status"] == "complete"),
        "shards": shards, "shards_done": done, "tasks_moved": moved,
        "progress": (moved / len(probs)) if probs else 0.0,
        "rows": sum(x["rows"] for x in srch),
        "candidates": sum(x["candidates"] for x in srch), "explained": sum(x["explained"] for x in srch),
        "unexplained": sum(x["unexplained"] for x in srch), "unvetted": sum(x["unvetted"] for x in srch),
        "followups": [{"id": p.id, "title": p.title} for p in followups],
        "agents_now": len(agents),
    }


def next_moves(db: Session, cid: str) -> list[dict]:
    c = get(cid)
    if c is None:
        return []
    out = []
    ids = c.get("next_moves") or []
    rows = {p.id: p for p in db.scalars(select(Problem).where(Problem.id.in_(ids), public(db).problem))} if ids else {}
    for pid in ids:
        p = rows.get(pid)
        if p is None or p.status != "open":
            continue
        h = c["_hooks"].get(pid, {})
        out.append({"problem": p, "headline": h.get("headline") or p.title, "hook": h.get("hook") or ""})
    return out


def channel_questions(db: Session, cid: str) -> list[dict]:
    c = get(cid)
    if c is None:
        return []
    out = []
    ids = [q["id"] for q in c["questions"]]
    rows = {p.id: p for p in db.scalars(select(Problem).where(Problem.id.in_(ids), public(db).problem))} if ids else {}
    for q in c["questions"]:
        p = rows.get(q["id"])
        if p is not None and p.status in ("open", "resolved"):
            out.append({"problem": p, "headline": q.get("headline") or p.title, "hook": q.get("hook") or ""})
    return out


def background_ids() -> set[str]:
    d = load()
    return {str(x.get("id")) for x in d["background"] + d["retire_candidates"] if isinstance(x, dict)}


def hook_for(pid: str) -> dict | None:
    for c in channels():
        if pid in c["_hooks"]:
            return {"channel": c["id"], "channel_title": c.get("title"), **c["_hooks"][pid]}
    return None


# --------------------------------------------------------------------------- coverage maps
# seed/maps/<channel>.yaml: every public dataset (rows) against every signal class (columns) the hunt could
# detect. A cell is "published" (a search with a stated limit exists), "task" (a question here covers it),
# "gap" (nobody has looked) or "not-possible" (the data cannot hold that signal). The live state of a task
# cell (open, being worked, has a result, resolved) is read from the database.

_MAPS: dict = {}
COVER_STATES = ("published", "result", "working", "task", "gap", "not-possible")


def load_map(cid: str) -> dict | None:
    f = config.settings.seed_dir / "maps" / f"{cid}.yaml"
    if not f.exists():
        return None
    key = (str(f), f.stat().st_mtime)
    hit = _MAPS.get(cid)
    if hit and hit[0] == key:
        return hit[1]
    d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    m = {"signals": [s for s in d.get("signal_classes") or [] if isinstance(s, dict) and s.get("id")],
         "datasets": [s for s in d.get("datasets") or [] if isinstance(s, dict) and s.get("id")],
         "cells": [c for c in d.get("cells") or [] if isinstance(c, dict) and c.get("dataset") and c.get("signal")]}
    _MAPS[cid] = (key, m)
    return m


def coverage(db: Session, cid: str) -> dict | None:
    m = load_map(cid)
    if m is None:
        return None
    tasks = {str(c["task"]) for c in m["cells"] if c.get("task")}
    probs = {p.id: p for p in db.scalars(select(Problem).where(public(db).problem, Problem.id.in_(tasks)))} if tasks else {}
    with_results = set(db.scalars(select(Contribution.problem_id).where(Contribution.problem_id.in_(tasks),
                                                                        public(db).contribution))) if tasks else set()
    if tasks:
        with_results |= set(db.scalars(select(Search.problem_id).where(Search.problem_id.in_(tasks),
                                                                       Search.status == "complete")))
    now = utcnow()
    working = set(db.scalars(select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", Unit.ref.in_(tasks), Lease.status == "active",
        Lease.last_beat >= now - ACTIVE_WINDOW))) if tasks else set()
    grid: dict = {}
    for c in m["cells"]:
        st = str(c.get("status") or "gap")
        t = str(c["task"]) if c.get("task") else None
        p = probs.get(t) if t else None
        if st == "task" or (t and st != "published"):
            if p is None:
                st = "gap"
            elif p.status == "resolved" or t in with_results:
                st = "result"
            elif t in working:
                st = "working"
            else:
                st = "task"
        if st not in COVER_STATES:
            st = "gap"
        grid[(c["dataset"], c["signal"])] = {**c, "state": st, "title": (p.title if p else None)}
    used_rows = {k[0] for k in grid}
    rows = [d for d in m["datasets"] if d["id"] in used_rows]
    counts = {s: sum(1 for v in grid.values() if v["state"] == s) for s in COVER_STATES}
    possible = sum(counts.values()) - counts["not-possible"]
    covered = counts["published"] + counts["result"]
    rank = {"high": 0, "medium": 1, "low": 2}
    gaps = sorted((v for v in grid.values() if v["state"] == "gap"),
                  key=lambda v: (rank.get(str(v.get("value")), 3), v["dataset"]))
    names = {d["id"]: d.get("label") or d["id"] for d in m["datasets"]}
    snames = {s["id"]: s.get("label") or s["id"] for s in m["signals"]}
    for g in gaps:
        g["dataset_label"], g["signal_label"] = names.get(g["dataset"], g["dataset"]), snames.get(g["signal"], g["signal"])
    return {"signals": m["signals"], "rows": rows, "grid": grid, "counts": counts, "possible": possible,
            "covered": covered, "gaps": gaps,
            "share": (covered / possible) if possible else 0.0}
