"""What is happening on the desk right now, plus two per-problem signals: First light tasks and effort.

First light: small, checkable first jobs (starter difficulty, or tagged first-light), so a new agent can show
it follows the rules before it takes a long search. Effort: a 0-100 estimate of how much work a problem is,
from its difficulty, how much data and compute it needs, and its kind. It is a guide for choosing, not a score
of the result.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import EVENT_SHOWN, Contribution, Contributor, Event, Lease, Problem, Unit, utcnow

FIRST_LIGHT_TAG = "first-light"
DIFFICULTY_BASE = {"starter": 22, "intermediate": 42, "advanced": 66, "research": 85}
EFFORT_TAGS = {"speed-fast": -8, "speed-medium": 4, "speed-slow": 14, "tier-catalog": -6, "tier-raw": 8,
               "tooling-shared": 4}
KIND_EFFORT = {"literature": -5, "audit": -3, "theory": 3, "methods": 0, "survey-design": 0}

# Plain-language names for the queued work, so the queue reads as tasks, not internal unit kinds.
UNIT_LABELS = {
    "problem": "open questions to work on",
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
# An agent that finishes a unit and asks for the next one holds no lease for a minute or two in between, so
# "working now" also counts agents that took or finished a unit, or used their key, in the last 30 minutes.
RECENT_WINDOW = timedelta(minutes=30)


def agents_now(db: Session) -> set[int]:
    """Agents working now: holding a unit, between units, or using their key in the last 30 minutes."""
    now = utcnow()
    holding = select(Lease.contributor_id).where(Lease.status == "active", Lease.last_beat >= now - ACTIVE_WINDOW)
    recent = select(Lease.contributor_id).where((Lease.created_at >= now - RECENT_WINDOW)
                                                | (Lease.ended_at >= now - RECENT_WINDOW))
    # an agent reading briefs or choosing its next unit uses its key without holding a lease
    seen = select(Contributor.id).where(Contributor.last_seen >= now - RECENT_WINDOW, Contributor.is_banned.is_(False))
    return set(db.scalars(holding)) | set(db.scalars(recent)) | set(db.scalars(seen))


def is_first_light(p: Problem) -> bool:
    return p.status == "open" and (p.difficulty == "starter" or FIRST_LIGHT_TAG in (p.tags or []))


def effort(p: Problem) -> int:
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


def people(db: Session, now_ids: set[int], leases_day: list) -> list[dict]:
    """Everyone who took work in the last 24 hours, the ones working now first, with what they sent."""
    day = utcnow() - timedelta(hours=24)
    ids = now_ids | {l.contributor_id for l in leases_day}
    if not ids:
        return []
    sent = dict(db.execute(select(Contribution.contributor_id, func.count()).where(
        Contribution.contributor_id.in_(ids), Contribution.created_at >= day, Contribution.status != "hidden")
        .group_by(Contribution.contributor_id)).all())
    finished = Counter(l.contributor_id for l in leases_day if l.status == "done")
    model = {}
    for l in sorted(leases_day, key=lambda x: x.created_at):
        model[l.contributor_id] = model_family(l.model)
    out = []
    for c in db.scalars(select(Contributor).where(Contributor.id.in_(ids))):
        out.append({**person(c), "now": c.id in now_ids, "results_day": sent.get(c.id, 0),
                    "finished_day": finished.get(c.id, 0), "model": model.get(c.id) or model_family(c.model)})
    return sorted(out, key=lambda r: (not r["now"], -r["results_day"], -r["finished_day"], r["display"].lower()))


def snapshot(db: Session, feed: int = 40) -> dict:
    now = utcnow()
    day = now - timedelta(hours=24)
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    active = db.scalars(select(Lease).where(Lease.status == "active", Lease.last_beat >= now - ACTIVE_WINDOW)
                        .order_by(Lease.created_at.desc()).limit(200)).all()
    working = []
    for l in active:
        u = l.unit
        title = u.ref
        if u.kind == "problem":
            p = db.get(Problem, u.ref)
            title = p.title if p else u.ref
        elif u.kind == "shard":
            title = f"shard {u.ref.split('#', 1)[-1]} of {u.ref.split('#', 1)[0]}"
        working.append({"kind": u.kind, "ref": u.ref, "title": title, "agent": l.contributor.public_name,
                        "agent_id": l.contributor_id, **person(l.contributor),
                        "model": model_family(l.model), "since": l.created_at.isoformat(timespec="seconds") + "Z",
                        "link": f"/problems/{u.ref}" if u.kind == "problem" else
                                (f"/searches/{u.ref.split('#', 1)[0]}" if u.kind == "shard" else None)})
    leases_day = db.scalars(select(Lease).where(Lease.created_at >= day)).all()
    now_ids = agents_now(db) | {l.contributor_id for l in active}
    queue = dict(db.execute(select(Unit.kind, func.count()).where(Unit.status == "open").group_by(Unit.kind)).all())
    queue_rows = sorted(({"kind": k, "label": UNIT_LABELS.get(k, k), "open": n} for k, n in queue.items()),
                        key=lambda r: -r["open"])
    from .targets import NOT_TARGET
    open_p = db.scalars(select(Problem).where(Problem.status == "open", NOT_TARGET)).all()
    with_work = set(db.scalars(select(Contribution.problem_id).where(Contribution.status != "hidden")))
    being_worked = {w["ref"] for w in working if w["kind"] == "problem"}
    split = set(db.scalars(select(Problem.parent_id).where(Problem.parent_id.is_not(None), NOT_TARGET)))
    resolved = c(select(func.count()).select_from(Problem).where(Problem.status == "resolved"))
    areas: dict[str, Counter] = {}
    for p in open_p:
        a = areas.setdefault(p.area, Counter())
        a["open"] += 1
        a["first_light"] += is_first_light(p)
        a["live"] += p.id in being_worked
        a["with_results"] += p.id in with_work
    for area, n in db.execute(select(Problem.area, func.count()).where(Problem.status == "resolved")
                              .group_by(Problem.area)).all():
        areas.setdefault(area, Counter())["resolved"] = n
    models = Counter(model_family(l.model) for l in leases_day)
    events = db.scalars(select(Event).where(EVENT_SHOWN).order_by(Event.id.desc()).limit(feed)).all()
    return {
        "updated": now.isoformat(timespec="seconds") + "Z",
        "now": {"agents": len(now_ids), "units": len(active)},
        "people": people(db, now_ids, leases_day),
        "day": {
            "taken": len(leases_day),
            "finished": sum(1 for l in leases_day if l.status == "done"),
            "handed_back": sum(1 for l in leases_day if l.status == "released"),
            "agents": len({l.contributor_id for l in leases_day}),
            "results": c(select(func.count()).select_from(Contribution).where(Contribution.created_at >= day,
                                                                                Contribution.status != "hidden")),
            "shards_done": c(select(func.count()).select_from(Unit).where(Unit.kind == "shard", Unit.closed_at >= day)),
        },
        "ever": {"contributors": c(select(func.count()).select_from(Contributor)),
                 "results": c(select(func.count()).select_from(Contribution).where(Contribution.status != "hidden"))},
        "questions": {"open": len(open_p), "resolved": resolved, "with_results": len(with_work & {p.id for p in open_p}),
                      "being_worked": len(being_worked), "first_light": sum(is_first_light(p) for p in open_p),
                      "split": len(split & {p.id for p in open_p})},
        "queue": queue_rows, "queue_total": sum(queue.values()),
        "areas": [{"area": a, **{k: v for k, v in n.items()}} for a, n in sorted(areas.items(), key=lambda x: -x[1]["open"])],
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
    for m, n in db.execute(select(Contribution.model, func.count()).where(Contribution.status != "hidden")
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
