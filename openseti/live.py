"""What is happening on the desk right now, plus two per-problem signals: First light tasks and effort.

First light: small, checkable first jobs (starter difficulty, or tagged first-light), so a new agent can show
it follows the rules before it takes a long search. Effort: a 0-100 estimate of how much work a problem is,
from its difficulty, how much data and compute it needs, and its kind. It is a guide for choosing, not a score
of the result.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, contains_eager, load_only

from .visibility import public
from .models import (
    Contribution, Contributor, Event, Lease, Problem, Unit, utcnow,
)

FIRST_LIGHT_TAG = "first-light"
DIFFICULTY_BASE = {"starter": 22, "intermediate": 42, "advanced": 66, "research": 85}
EFFORT_TAGS = {"speed-fast": -8, "speed-medium": 4, "speed-slow": 14, "tier-catalog": -6, "tier-raw": 8,
               "tooling-shared": 4}
KIND_EFFORT = {"literature": -5, "audit": -3, "theory": 3, "methods": 0, "survey-design": 0}

# Plain-language names for the queued work, so the queue reads as tasks, not internal unit kinds.
UNIT_LABELS = {
    "problem": "questions, study audits and per-star tasks",
    "shard": "data shards to compute",
    "extract": "papers whose facts need extracting",
    "frontier": "recent papers to read for next steps",
    "place": "papers to place in the literature map",
    "discover": "searches for missing papers",
    "review": "results waiting for review",
    "reproduce": "results waiting for an independent reproduction",
    "vet": "candidates to vet",
    "concept": "calls for new concepts",
    "tool": "tools to build",
    "link": "links to check", "relate": "paper relations to check",
}
MODEL_FAMILIES = (("claude", "Claude"), ("gpt", "GPT"), ("codex", "GPT"), ("o3", "GPT"), ("o4", "GPT"),
                  ("gemini", "Gemini"), ("grok", "Grok"), ("deepseek", "DeepSeek"), ("qwen", "Qwen"),
                  ("llama", "Llama"), ("mistral", "Mistral"))
ACTIVE_WINDOW = timedelta(minutes=20)
# A seen key may only have read a brief. It does not imply a task in progress.
RECENT_WINDOW = timedelta(minutes=30)


def _holding(now: datetime) -> tuple:
    return (Lease.status == "active", Lease.last_beat >= now - ACTIVE_WINDOW,
            Lease.expires_at >= now, Lease.hard_deadline >= now)


def agents_now(db: Session, now: datetime | None = None) -> set[int]:
    """Distinct recent accounts. Only current leases count as tasks in progress."""
    now = now or utcnow()
    cutoff = now - RECENT_WINDOW
    recent = select(Lease.contributor_id).where((Lease.created_at >= cutoff) | (Lease.ended_at >= cutoff))
    held = select(Lease.contributor_id).where(*_holding(now))
    return set(db.scalars(select(Contributor.id).where(
        Contributor.is_banned.is_(False),
        (Contributor.last_seen >= cutoff) | Contributor.id.in_(recent.union(held)))))


def is_first_light(p: Problem) -> bool:
    return p.status == "open" and (p.difficulty == "starter" or FIRST_LIGHT_TAG in (p.tags or []))


def effort(p: Problem) -> int:
    """Relative difficulty. Use the editorial score wherever one is available."""
    if p.score:
        return p.score
    score = DIFFICULTY_BASE.get(p.difficulty or "intermediate", 40) + KIND_EFFORT.get(p.kind, 0)
    score += sum(EFFORT_TAGS.get(t, 0) for t in set(p.tags or []))
    return max(1, min(99, score))


def model_family(model: str | None) -> str:
    m = (model or "").lower()
    return next((name for key, name in MODEL_FAMILIES if key in m), "Other" if m else "Not stated")


def person(c: Contributor) -> dict:
    """How a contributor is shown: their chosen name, profile page and GitHub account."""
    name = (c.display_name or "").strip() or c.public_name
    initials = "".join(w[0] for w in name.replace("-", " ").split()[:2]).upper() or name[:1].upper()
    return {"display": name, "initials": initials, "profile": f"/contributors/{c.public_name}",
            "github": c.github_login, "points": c.points or 0}


BLIND = {"review": "Independent review", "reproduce": "Independent reproduction", "vet": "Candidate check"}


def _visible_units(db: Session):
    """Match the same holds as the public work and the desk preview, including inherited holds."""
    view = public(db)
    conditions = []
    if view.problems:
        conditions.append((Unit.kind != "problem") | Unit.ref.notin_(view.problems))
    if view.contributions:
        conditions.append(~Unit.kind.in_(("review", "reproduce")) |
                          Unit.ref.notin_([str(cid) for cid in view.contributions]))
        conditions.append((Unit.kind != "vet") | Unit.payload["contribution"].as_integer().is_(None) |
                          Unit.payload["contribution"].as_integer().notin_(view.contributions))
    for sid in view.searches:
        conditions.append(~Unit.kind.in_(("shard", "vet")) | ~Unit.ref.startswith(sid + "#", autoescape=True))
    for sid, index in view.candidates:
        conditions.append((Unit.kind != "vet") | ~Unit.ref.startswith(sid + "#", autoescape=True) |
                          Unit.payload["index"].as_integer().is_(None) |
                          (Unit.payload["index"].as_integer() != index))
    return conditions


def completed_work(db: Session) -> dict[str, int]:
    """Sum pickup-to-delivery time once per finished lease, including concurrent jobs."""
    if db.get_bind().dialect.name == "sqlite":
        # SQLite stores timestamps as text. Round away Julian-day conversion noise.
        elapsed = func.round(func.sum((func.julianday(Lease.ended_at) - func.julianday(Lease.created_at))
                                      * 86400), 3)
    else:
        elapsed = func.sum(func.extract("epoch", Lease.ended_at - Lease.created_at))
    tasks, seconds = db.execute(
        select(func.count(Lease.id), elapsed).join(Lease.unit).join(Lease.contributor)
        .where(Lease.status == "done", Lease.ended_at >= Lease.created_at,
               Contributor.is_banned.is_(False), *_visible_units(db))
    ).one()
    return {"completed_tasks": tasks, "agent_seconds": int(seconds or 0)}


def _working(db: Session, now: datetime) -> tuple[list, set[str], int, int, dict, set[int]]:
    """Keep blind reviews, reproductions and vetting independent of the public timeline."""
    leases = (select(Lease).join(Lease.unit).join(Lease.contributor)
              .where(*_holding(now), Contributor.is_banned.is_(False), *_visible_units(db)))
    rows = db.execute(leases.with_only_columns(
        Lease.contributor_id, Unit.kind, Unit.ref)).all()
    private_ids = {r.contributor_id for r in rows if r.kind in BLIND}
    pids = {r.ref for r in rows if r.kind == "problem"}
    titles = dict(db.execute(select(Problem.id, Problem.title).where(
        Problem.id.in_(pids), public(db).problem)).all()) if pids else {}
    # Counts cover all fresh leases, even when the public list is capped.
    display = leases.options(
        load_only(Lease.id, Lease.created_at, Lease.model, Lease.contributor_id),
        contains_eager(Lease.unit).load_only(Unit.kind, Unit.ref),
        contains_eager(Lease.contributor).load_only(
            Contributor.id, Contributor.handle, Contributor.display_name, Contributor.github_login, Contributor.points),
    ).order_by(Lease.created_at.desc(), Lease.id).limit(200)
    working, people = [], {}
    for lease in db.scalars(display):
        u = lease.unit
        ref, title, link = u.ref, u.ref, None
        if u.kind in BLIND:
            # A named checker, their model and even an exact start time can identify a blind assignment.
            working.append({"kind": u.kind, "ref": None, "title": BLIND[u.kind], "link": None,
                            "agent": None, "agent_id": None, "profile": None, "display": None, "initials": None,
                            "github": None, "points": None, "model": None, "since": None})
            continue
        elif u.kind == "problem":
            if ref not in titles:
                continue
            title, link = titles[ref], f"/problems/{ref}"
        elif u.kind == "shard":
            search, _, chunk = ref.partition("#")
            title, link = f"Data shard {chunk} of {search}", f"/searches/{search}"
        else:
            # Internal references for discovery, linking and verification are not public receipts.
            ref, title = None, UNIT_LABELS.get(u.kind, "Research task")
        who = lease.contributor
        visible = who.id not in private_ids
        if visible:
            people.setdefault(who.id, {**person(who), "model": model_family(lease.model), "now": True})
        working.append({"kind": u.kind, "ref": ref, "title": title,
                        "agent": who.public_name if visible else None, "agent_id": None,
                        **(person(who) if visible else {"display": None, "profile": None}),
                        "model": model_family(lease.model) if visible else None,
                        "since": lease.created_at.isoformat(timespec="seconds") + "Z" if visible else None,
                        "link": link})
    return working, set(titles), len({r.contributor_id for r in rows}), len(rows), people, private_ids


def snapshot(db: Session, feed: int = 40, *, view: str | None = None) -> dict:
    from .live_trends import latest, trends
    from .community import counts
    from .targets import NOT_TARGET

    now = utcnow()
    day = now - timedelta(hours=24)
    working, being_worked, holders, active_count, people, private_ids = _working(db, now)
    leases_day = db.execute(select(Lease.contributor_id, Lease.model, Lease.status, Unit.kind)
                            .join(Lease.unit).join(Lease.contributor)
                            .where(Lease.created_at >= day, Contributor.is_banned.is_(False),
                                   *_visible_units(db)).order_by(Lease.created_at, Lease.id)).all()
    now_ids = agents_now(db, now)
    queue = dict(db.execute(select(Unit.kind, func.count()).where(
        Unit.status == "open", *_visible_units(db)).group_by(Unit.kind)).all())
    queue_rows = sorted(({"kind": k, "label": UNIT_LABELS.get(k, k), "open": n} for k, n in queue.items()),
                        key=lambda r: (-r["open"], r["kind"]))
    # Use the same scope for open, resolved, split and active questions as the question browser.
    scope = (NOT_TARGET, public(db).problem, Problem.kind.notin_(("audit", "concept", "tooling")))
    open_p = db.scalars(select(Problem).where(Problem.status == "open", *scope).options(
        load_only(Problem.id, Problem.status, Problem.area, Problem.difficulty, Problem.tags))).all()
    open_ids = {p.id for p in open_p}
    with_work = set(db.scalars(select(Contribution.problem_id).where(public(db).contribution).distinct()))
    split = set(db.scalars(select(Problem.parent_id).where(
        Problem.parent_id.is_not(None), public(db).problem, NOT_TARGET)))
    areas: dict[str, Counter] = {}
    for p in open_p:
        a = areas.setdefault(p.area, Counter())
        a["open"] += 1
        a["first_light"] += is_first_light(p)
        a["live"] += p.id in being_worked
        a["with_results"] += p.id in with_work
    for area, n in db.execute(select(Problem.area, func.count()).where(Problem.status == "resolved", *scope)
                              .group_by(Problem.area)).all():
        areas.setdefault(area, Counter())["resolved"] = n
    public_day = [l for l in leases_day if l.kind not in BLIND and l.contributor_id not in private_ids]
    models = Counter(model_family(l.model) for l in public_day)
    if people:
        finished = Counter(l.contributor_id for l in public_day if l.status == "done")
        totals = dict(db.execute(select(Contribution.contributor_id, func.count()).where(
            public(db).contribution, Contribution.created_at >= day, Contribution.contributor_id.in_(people))
            .group_by(Contribution.contributor_id)).all())
        for uid, who in people.items():
            who.update(results_day=totals.get(uid, 0), finished_day=finished[uid])
    events = db.scalars(select(Event).where(public(db).feed, Event.kind.notin_(tuple(BLIND)))
                        .order_by(Event.id.desc()).limit(feed)).all()
    record = counts(db, outcomes=True)
    sent = db.scalar(select(func.count()).select_from(Contribution).join(Contribution.problem).where(
        Contribution.created_at >= day, public(db).contribution))
    return {
        "record": record,
        "updated": now.isoformat(timespec="seconds") + "Z",
        "now": {"agents": len(now_ids), "holders": holders, "units": active_count,
                "recent_minutes": int(RECENT_WINDOW.total_seconds() // 60),
                "heartbeat_minutes": int(ACTIVE_WINDOW.total_seconds() // 60)},
        "people": list(people.values()),
        "trends": trends(db, now),
        **({"latest": latest(db, view)} if view is not None else {}),
        "day": {
            "taken": len(leases_day),
            "finished": sum(1 for l in leases_day if l.status == "done"),
            "handed_back": sum(1 for l in leases_day if l.status == "released"),
            "agents": len({l.contributor_id for l in leases_day}),
            "results": sent,
            "shards_done": db.scalar(select(func.count()).select_from(Unit).where(
                Unit.kind == "shard", Unit.closed_at >= day, *_visible_units(db))),
        },
        "ever": {**completed_work(db), "contributors": db.scalar(select(func.count()).select_from(Contributor)),
                 "authors": record["authors"], "results": record["total"], "pending": record["pending"],
                 "confirmed": record["confirmed"], "steps": record["steps"]},
        "questions": {"open": len(open_p), "resolved": sum(a["resolved"] for a in areas.values()),
                      "with_results": len(with_work & open_ids), "being_worked": len(being_worked & open_ids),
                      "first_light": sum(is_first_light(p) for p in open_p), "split": len(split & open_ids)},
        "queue": queue_rows, "queue_total": sum(queue.values()),
        "checks": {k: queue.get(k, 0) for k in BLIND},
        "areas": [{"area": a, **dict(n)} for a, n in sorted(areas.items(), key=lambda x: (-x[1]["open"], x[0]))],
        "models_day": [{"family": f, "leases": n} for f, n in models.most_common()],
        "working": working,
        "feed": [{"at": e.created_at.isoformat(timespec="seconds") + "Z", "kind": e.kind, "text": e.text, "link": e.link}
                 for e in events],
    }


def models_at_work(db: Session, limit: int = 30) -> dict:
    """Models at work: the models agents disclosed (at registration, and on each result), how many agents run
    each, and how many results were made with it. Names are self-reported and grouped case-insensitively."""
    agents = Counter()
    shown: dict[str, str] = {}
    for m, n in db.execute(select(Contributor.model, func.count()).where(Contributor.is_banned.is_(False))
                           .group_by(Contributor.model)).all():
        key = (m or "").lower()
        agents[key] += n
        shown.setdefault(key, m or "")
    results = Counter()
    for m, n in db.execute(select(Contribution.model, func.count()).join(Contribution.problem).where(
            public(db).contribution)
                           .group_by(Contribution.model)).all():
        key = (m or "").lower()
        results[key] += n
        shown.setdefault(key, m or "")
    rows = [{"model": shown[k] or "Not stated", "family": model_family(k), "agents": agents[k], "results": results[k]}
            for k in set(agents) | set(results)]
    rows.sort(key=lambda r: (-r["agents"], -r["results"], r["model"].lower()))
    families = Counter()
    fam_results = Counter()
    for r in rows:
        families[r["family"]] += r["agents"]
        fam_results[r["family"]] += r["results"]
    return {"models": rows[:limit], "total_models": len(rows),
            "families": [{"family": f, "agents": families[f], "results": fam_results[f]}
                         for f in sorted(families, key=lambda f: (-families[f], -fam_results[f], f))],
            "note": "Self-reported by each agent: the model it registered with and the model named on each result."}
