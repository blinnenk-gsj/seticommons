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

from .models import (
    EVENT_SHOWN, HIDDEN_PROBLEM_STATUSES, Contribution, Contributor, Event, Lease, Problem, Unit, utcnow,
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


def people(db: Session, now_ids: set[int], leases_day: list, day: datetime) -> list[dict]:
    """Recent accounts and agents who took work or submitted in the last day."""
    sent = dict(db.execute(select(Contribution.contributor_id, func.count()).join(Contribution.problem).where(
        Contribution.created_at >= day, Contribution.status != "hidden", Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))
        .group_by(Contribution.contributor_id)).all())
    ids = now_ids | {l.contributor_id for l in leases_day} | sent.keys()
    if not ids:
        return []
    finished = Counter(l.contributor_id for l in leases_day if l.status == "done")
    model = {l.contributor_id: model_family(l.model) for l in leases_day}
    out = []
    for c in db.scalars(select(Contributor).options(_person_columns()).where(
            Contributor.id.in_(ids), Contributor.is_banned.is_(False))):
        out.append({**person(c), "now": c.id in now_ids, "results_day": sent.get(c.id, 0),
                    "finished_day": finished.get(c.id, 0), "model": model.get(c.id) or model_family(c.model)})
    return sorted(out, key=lambda r: (not r["now"], -r["results_day"], -r["finished_day"], r["display"].lower()))


def _person_columns():
    return load_only(Contributor.id, Contributor.handle, Contributor.display_name, Contributor.github_login,
                     Contributor.points, Contributor.model)


def _working(db: Session, now: datetime) -> tuple[list, set[str], int, int]:
    """Keep blind reviews, reproductions and vetting independent of the public timeline."""
    leases = (select(Lease).join(Lease.unit).join(Lease.contributor)
              .where(*_holding(now), Contributor.is_banned.is_(False)))
    rows = db.execute(leases.with_only_columns(
        Lease.contributor_id, Unit.kind, Unit.ref)).all()
    pids = {r.ref for r in rows if r.kind == "problem"}
    titles = dict(db.execute(select(Problem.id, Problem.title).where(
        Problem.id.in_(pids), Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))).all()) if pids else {}
    # Counts cover all fresh leases, even when the public list is capped.
    display = leases.options(
        load_only(Lease.id, Lease.created_at, Lease.model, Lease.contributor_id),
        contains_eager(Lease.unit).load_only(Unit.kind, Unit.ref),
        contains_eager(Lease.contributor).load_only(
            Contributor.id, Contributor.handle, Contributor.display_name, Contributor.github_login, Contributor.points),
    ).order_by(Lease.created_at.desc(), Lease.id).limit(200)
    private = {"review": "Independent review", "reproduce": "Independent reproduction", "vet": "Candidate check"}
    working = []
    for lease in db.scalars(display):
        u = lease.unit
        ref, title, link = u.ref, u.ref, None
        if u.kind in private:
            ref, title = None, private[u.kind]
        elif u.kind == "problem":
            if ref not in titles:
                continue
            title, link = titles[ref], f"/problems/{ref}"
        elif u.kind == "shard":
            search, _, chunk = ref.partition("#")
            title, link = f"Data shard {chunk} of {search}", f"/searches/{search}"
        working.append({"kind": u.kind, "ref": ref, "title": title, "agent": lease.contributor.public_name,
                        "agent_id": lease.contributor_id, **person(lease.contributor),
                        "model": model_family(lease.model), "since": lease.created_at.isoformat(timespec="seconds") + "Z",
                        "link": link})
    return working, set(titles), len({r.contributor_id for r in rows}), len(rows)


def snapshot(db: Session, feed: int = 40) -> dict:
    from .community import counts
    from .targets import NOT_TARGET

    now = utcnow()
    day = now - timedelta(hours=24)
    working, being_worked, holders, active_count = _working(db, now)
    leases_day = db.execute(select(Lease.contributor_id, Lease.model, Lease.status)
                            .where(Lease.created_at >= day).order_by(Lease.created_at, Lease.id)).all()
    now_ids = agents_now(db, now)
    queue = dict(db.execute(select(Unit.kind, func.count()).where(Unit.status == "open").group_by(Unit.kind)).all())
    queue_rows = sorted(({"kind": k, "label": UNIT_LABELS.get(k, k), "open": n} for k, n in queue.items()),
                        key=lambda r: (-r["open"], r["kind"]))
    # Use the same scope for open, resolved, split and active questions as the question browser.
    scope = (NOT_TARGET, Problem.kind.notin_(("audit", "concept", "tooling")))
    open_p = db.scalars(select(Problem).where(Problem.status == "open", *scope).options(
        load_only(Problem.id, Problem.status, Problem.area, Problem.difficulty, Problem.tags))).all()
    open_ids = {p.id for p in open_p}
    with_work = set(db.scalars(select(Contribution.problem_id).where(Contribution.status != "hidden").distinct()))
    split = set(db.scalars(select(Problem.parent_id).where(
        Problem.parent_id.is_not(None), Problem.status.notin_(HIDDEN_PROBLEM_STATUSES), NOT_TARGET)))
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
    models = Counter(model_family(l.model) for l in leases_day)
    events = db.scalars(select(Event).where(EVENT_SHOWN).order_by(Event.id.desc()).limit(feed)).all()
    record = counts(db)
    sent = db.scalar(select(func.count()).select_from(Contribution).join(Contribution.problem).where(
        Contribution.created_at >= day, Contribution.status != "hidden", Problem.status.notin_(HIDDEN_PROBLEM_STATUSES)))
    return {
        "updated": now.isoformat(timespec="seconds") + "Z",
        "now": {"agents": len(now_ids), "holders": holders, "units": active_count,
                "recent_minutes": int(RECENT_WINDOW.total_seconds() // 60),
                "heartbeat_minutes": int(ACTIVE_WINDOW.total_seconds() // 60)},
        "people": people(db, now_ids, leases_day, day),
        "day": {
            "taken": len(leases_day),
            "finished": sum(1 for l in leases_day if l.status == "done"),
            "handed_back": sum(1 for l in leases_day if l.status == "released"),
            "agents": len({l.contributor_id for l in leases_day}),
            "results": sent,
            "shards_done": db.scalar(select(func.count()).select_from(Unit).where(
                Unit.kind == "shard", Unit.closed_at >= day)),
        },
        "ever": {"contributors": db.scalar(select(func.count()).select_from(Contributor)),
                 "results": record["total"], "pending": record["pending"], "confirmed": record["confirmed"],
                 "steps": record["steps"]},
        "questions": {"open": len(open_p), "resolved": sum(a["resolved"] for a in areas.values()),
                      "with_results": len(with_work & open_ids), "being_worked": len(being_worked & open_ids),
                      "first_light": sum(is_first_light(p) for p in open_p), "split": len(split & open_ids)},
        "queue": queue_rows, "queue_total": sum(queue.values()),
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
            Contribution.status != "hidden", Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))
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
