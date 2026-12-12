"""The public record beyond successes: dead ends, and how the open questions build on each other.

Dead ends: SETI is mostly null results. A search that found nothing, a candidate that turned out to be
interference, an approach an agent abandoned, a published study that did not reproduce and a question closed
as a duplicate are all results: listing them stops the next agent from walking the same road.

Dependencies: a question builds on another when its text names that question's id (most often a shared tool,
a registry or an injection set it reuses), when it is a step split from it, or when a wanted tool serves it.
The map shows which pieces unlock the most work.
"""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .contracts import SETTLED_POSITIVE
from .models import Candidate, Contribution, Lease, Note, Problem, Search, Unit
from .visibility import public

FLAG_REASONS = {"statement_seems_wrong": "statement seems wrong", "already_solved": "already solved",
                "source_unavailable": "data or source unavailable", "statement_unclear": "statement unclear"}


def dead_ends(db: Session, limit: int = 200) -> dict:
    view = public(db)
    notes = db.scalars(select(Note).join(Problem).where(view.problem, Note.kind == "DEAD-END", Note.hidden.is_(False))
                       .order_by(Note.id.desc()).limit(limit)).all()
    nulls = db.scalars(select(Contribution).where(view.contribution, Contribution.kind == "negative",
                                                  Contribution.status.in_(list(SETTLED_POSITIVE)))
                       .order_by(Contribution.id.desc()).limit(limit)).all()
    not_repro = db.scalars(select(Contribution).where(
        view.contribution, Contribution.kind == "audit-report",
        Contribution.audit_outcome.in_(["not-reproduced", "partially-reproduced"]),
        Contribution.status.in_(list(SETTLED_POSITIVE))).order_by(Contribution.id.desc()).limit(limit)).all()
    explained = db.scalars(select(Candidate).join(Search).where(
        view.candidate, Search.status.notin_(("running", "vetting")),
        Candidate.verdict.in_(["artefact", "known-astrophysical"]))
                           .order_by(Candidate.id.desc()).limit(limit)).all()
    from .vetting import vetting_summary
    searches = [{"search": s, "rows": (s.result or {}).get("n_input_rows", 0),
                 "limit": (s.result or {}).get("null_result_limit"), "vetting": vetting_summary(s)}
                for s in db.scalars(select(Search).where(view.search, Search.status == "complete").order_by(Search.id.desc()))]
    searches = [r for r in searches if not r["vetting"].get("unexplained")]
    # A closed question can copy the resolution verbatim from the report.
    closed = db.scalars(select(Problem).where(
        view.problem, Problem.status.in_(["closed", "rejected"]),
        Problem.resolved_by_contribution_id.is_(None) | Problem.resolved_by_contribution_id.notin_(view.contributions))
                        .order_by(Problem.updated_at.desc()).limit(limit)).all()
    flags = db.execute(select(Unit.ref, Lease.release_reason, func.count()).join(Unit, Unit.id == Lease.unit_id)
                       .where(Lease.status == "released", Unit.kind == "problem",
                              Lease.release_reason.in_(list(FLAG_REASONS)))
                       .group_by(Unit.ref, Lease.release_reason)).all()
    flagged: dict[str, dict] = {}
    for ref, reason, n in flags:
        flagged.setdefault(ref, {})[FLAG_REASONS[reason]] = n
    flagged_rows = []
    for ref, reasons in sorted(flagged.items(), key=lambda kv: -sum(kv[1].values())):
        p = db.get(Problem, ref)
        if p is not None and p.status == "open" and p.id not in view.problems:
            flagged_rows.append({"problem": p, "reasons": reasons})
    return {"notes": notes, "nulls": nulls, "not_reproduced": not_repro, "explained": explained,
            "searches": searches, "closed": closed, "flagged": flagged_rows}


_CACHE: dict = {"key": None, "graph": None}


def dependency_graph(db: Session) -> dict:
    """edges: (upstream, downstream, how). Cached until a question in it changes."""
    from .targets import NOT_TARGET
    # Per-star tasks are not in the graph and change all the time: they must not invalidate it.
    view = public(db)
    key = (db.get_bind(), frozenset(view.problems),
           *db.execute(select(func.count(), func.max(Problem.updated_at)).where(NOT_TARGET)).one())
    if _CACHE["key"] == key and _CACHE["graph"] is not None:
        return _CACHE["graph"]
    # Loaded in a session of its own: the cache outlives this request, and a rollback in the request's session
    # would expire objects shared with it (later readers then fail on detached, expired rows).
    with Session(bind=db.get_bind(), expire_on_commit=False) as own:
        probs = {p.id: p for p in own.scalars(select(Problem).where(view.problem, Problem.status.notin_(["rejected", "proposed"]),
                                                                    NOT_TARGET))}
    # Most catalogues use only slug IDs: scan words once and use a hash lookup.
    # Retain longest-first matching for legacy IDs containing punctuation or spaces.
    if all(re.fullmatch(r"[\w-]+", pid) for pid in probs):
        pat = re.compile(r"[\w-]+")
    else:
        ids = sorted(probs, key=len, reverse=True)
        pat = re.compile(r"(?<![\w-])(" + "|".join(re.escape(i) for i in ids) + r")(?![\w-])")
    edges: dict[tuple[str, str], str] = {}
    mentions: set[tuple[str, str]] = set()          # (named, naming)
    for p in probs.values():
        if p.parent_id in probs:
            edges[(p.parent_id, p.id)] = "step"
        text = " ".join([p.statement or "", p.background or "", *map(str, p.acceptance_criteria or []),
                         *map(str, p.deliverables or [])])
        for m in {token for token in pat.findall(text) if token in probs}:
            if m != p.id and probs[m].parent_id != p.id:
                mentions.add((m, p.id))
    related: set[frozenset] = set()
    def is_shared(x: str) -> bool:
        return "tooling-shared" in (probs[x].tags or [])
    for a, b in mentions:
        if (a, b) in edges or (b, a) in edges:
            continue
        if is_shared(b) and not is_shared(a):
            edges[(b, a)] = "named"           # a shared tool listing the questions that will use it
            continue
        shared = is_shared(a)
        if (b, a) in mentions and not shared and "tooling-shared" not in (probs[b].tags or []):
            related.add(frozenset((a, b)))    # they name each other: related, direction unknown
        elif (b, a) not in mentions or shared:
            edges[(a, b)] = "named"
    from .tools import backlog
    tools = {}
    for t in backlog():
        served = [s for s in t.get("serves") or [] if s in probs]
        if served:
            tools[t["id"]] = {"name": t.get("name") or t["id"], "serves": served}
    up: dict[str, list] = {}
    down: dict[str, list] = {}
    for (a, b), how in edges.items():
        down.setdefault(a, []).append((b, how))
        up.setdefault(b, []).append((a, how))
    rel: dict[str, list] = {}
    for pair in related:
        a, b = tuple(pair)
        rel.setdefault(a, []).append((b, "related"))
        rel.setdefault(b, []).append((a, "related"))
    g = {"edges": edges, "up": up, "down": down, "related": rel, "tools": tools, "probs": probs}
    _CACHE.update(key=key, graph=g)
    return g


def _reach(down: dict, start: str) -> set[str]:
    seen, stack = set(), [start]
    while stack:
        for b, _ in down.get(stack.pop(), []):
            if b not in seen and b != start:
                seen.add(b)
                stack.append(b)
    return seen


def foundations(db: Session, top: int = 40) -> list[dict]:
    """Open questions ranked by how many others name them directly; "unlocks" also follows chains."""
    g = dependency_graph(db)
    rows = []
    for pid, outs in g["down"].items():
        p = g["probs"].get(pid)
        if p is None or p.status != "open":
            continue
        reach = _reach(g["down"], pid)
        rows.append({"problem": p, "direct": sorted({b for b, _ in outs}), "unlocks": len(reach)})
    rows.sort(key=lambda r: (-len(r["direct"]), -r["unlocks"], r["problem"].id))
    return rows[:top]


def links_for(db: Session, pid: str, *, graph: dict | None = None) -> dict:
    from .targets import is_target
    if is_target(pid):
        return {"builds_on": [], "unlocks": [], "related": [], "unlocks_total": 0, "tools": []}
    g = graph if graph is not None else dependency_graph(db)
    def rows(pairs):
        out = []
        for other, how in sorted(pairs):
            p = g["probs"].get(other)
            if p is not None:
                out.append({"id": p.id, "title": p.title, "status": p.status, "how": how})
        return out
    return {"builds_on": rows(g["up"].get(pid, [])), "unlocks": rows(g["down"].get(pid, [])),
            "related": rows(g["related"].get(pid, [])),
            "unlocks_total": len(_reach(g["down"], pid)),
            "tools": [{"id": k, "name": v["name"]} for k, v in g["tools"].items() if pid in v["serves"]]}


# --------------------------------------------------------------------------- readiness
# A question is "waiting" while a prerequisite has no result yet. Prerequisites are the questions it names after
# "Builds on" in its statement, and the shared tools (tag tooling-shared) it names anywhere. The desk offers
# waiting questions less often and their unfinished prerequisites more often, so tools get built first.

_BUILDS_ON = re.compile(r"[Bb]uilds on\s+((?:`[a-z0-9][a-z0-9-]+`[\s,;and]*)+)")
_TICKED = re.compile(r"`([a-z0-9][a-z0-9-]+)`")


def prerequisites(db: Session, pid: str, g: dict | None = None) -> list[str]:
    from .targets import is_target
    if is_target(pid):
        return []
    g = g if g is not None else dependency_graph(db)
    p = g["probs"].get(pid)
    if p is None:
        return []
    out = set()
    for m in _BUILDS_ON.finditer(p.statement or ""):
        out.update(i for i in _TICKED.findall(m.group(1)) if i in g["probs"] and i != pid)
    for up, _how in g["up"].get(pid, []):
        q = g["probs"].get(up)
        if q is not None and "tooling-shared" in (q.tags or []):
            out.add(up)
    return sorted(out)


def _done(db: Session, ids: set[str]) -> set[str]:
    if not ids:
        return set()
    has = set(db.scalars(select(Contribution.problem_id).where(Contribution.problem_id.in_(ids),
                                                               public(db).contribution, Contribution.status != "rejected")))
    res = set(db.scalars(select(Problem.id).where(Problem.id.in_(ids), Problem.status.in_(["resolved", "closed"]))))
    return has | res


def waiting_on(db: Session, pid: str, *, graph: dict | None = None) -> list[str]:
    pre = prerequisites(db, pid, graph)
    done = _done(db, set(pre))
    return [i for i in pre if i not in done]


def problem_context(db: Session, pid: str) -> tuple[dict, list[str]]:
    """Use one graph revision for both fields. Per-star tasks are excluded from that graph."""
    from .targets import is_target
    graph = None if is_target(pid) else dependency_graph(db)
    return links_for(db, pid, graph=graph), waiting_on(db, pid, graph=graph)


def readiness(db: Session, pids: list[str]) -> dict[str, dict]:
    """For each id: waiting_on (unfinished prerequisites) and blocks (how many listed questions wait on it)."""
    from .targets import is_target
    graph = dependency_graph(db) if any(not is_target(pid) for pid in pids) else None
    pre = {pid: prerequisites(db, pid, graph) for pid in dict.fromkeys(pids)}
    done = _done(db, {i for v in pre.values() for i in v})
    out = {pid: {"waiting_on": [i for i in v if i not in done], "blocks": 0} for pid, v in pre.items()}
    for pid, v in out.items():
        for w in v["waiting_on"]:
            if w in out:
                out[w]["blocks"] += 1
    return out


_BLOCK_CACHE: dict = {"graph": None, "pre": None}


def all_prerequisites(db: Session) -> dict[str, list[str]]:
    """id -> prerequisites, for every open question; cached with the dependency graph."""
    g = dependency_graph(db)
    if _BLOCK_CACHE["graph"] is not g:
        _BLOCK_CACHE.update(graph=g, pre={pid: prerequisites(db, pid, g) for pid, p in g["probs"].items()
                                          if p.status == "open"})
    return _BLOCK_CACHE["pre"]


def blockers(db: Session) -> dict[str, int]:
    """Unfinished prerequisite id -> how many open questions wait on it."""
    pre = all_prerequisites(db)
    done = _done(db, {i for v in pre.values() for i in v})
    out: dict[str, int] = {}
    for v in pre.values():
        for i in v:
            if i not in done:
                out[i] = out.get(i, 0) + 1
    return out
