"""Maintainer launch controls: switches a maintainer changes at runtime, without a restart.

Every control is a DB Setting row, so a change made through one server process reaches all of them. Each
process keeps a snapshot of the control rows for CACHE_TTL_S seconds (one small SELECT per process per few
seconds); the process that made a change drops its snapshot at once, the others pick it up within the TTL.

Controls (Setting keys):
  registration      "open" | "invite" | "closed"; "invite" needs a code from invite_codes
  read_only         {"retry_after_s", "reason"} while every state-changing /api/v1 request (except /admin) is
                    paused, else absent
  ip_blocklist      list of addresses or CIDR ranges answered 403 (security.client_ip decides the address)
  disabled_kinds    work kinds the desk does not offer
  kind_shares       {kind: 0-1}: the share of requests a kind is offered to (a throttle)
  paused_searches   search ids whose shards and vet units are not offered
  candidate_hold    when true, follow-ups of unexplained candidates open held until a maintainer releases them
  limits            {name: int} overriding config.settings for the names in LIMIT_KEYS
"""
from __future__ import annotations

import ipaddress
import logging
import os
import secrets
import threading
import time
from collections import deque
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from . import config
from .models import (
    EVENT_SHOWN, AdminAction, Answer, Contribution, Contributor, Event, InviteCode, LedgerEntry, Lease, Note, Problem,
    Review, Setting, Unit, utcnow,
)

log = logging.getLogger("openseti.controls")
CACHE_TTL_S = 3.0
REGISTRATION_MODES = ("open", "invite", "closed")
LIMIT_KEYS = ("start_capacity", "max_capacity", "requests_per_minute", "ip_requests_per_minute",
              "registrations_per_hour_per_ip")
CONTROL_KEYS = ("registration", "read_only", "ip_blocklist", "disabled_kinds", "kind_shares", "paused_searches",
                "candidate_hold", "limits")

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": -1e9, "values": {}, "nets_src": None, "nets": []}


# ---------------------------------------------------------------- the snapshot

def invalidate() -> None:
    with _lock:
        _cache["at"] = -1e9


def stale() -> bool:
    return time.monotonic() - _cache["at"] >= CACHE_TTL_S


def snapshot() -> dict:
    """The control rows, at most CACHE_TTL_S seconds old. On a database error the last snapshot is kept."""
    if not stale():
        return _cache["values"]
    from .db import engine
    try:
        with engine().connect() as conn:
            rows = conn.execute(select(Setting.key, Setting.value).where(Setting.key.in_(CONTROL_KEYS))).all()
    except Exception as e:   # noqa: BLE001 - controls must never take a request down
        log.warning("control settings not read: %s", e)
        return _cache["values"]
    with _lock:
        _cache["values"] = {k: v for k, v in rows}
        _cache["at"] = time.monotonic()
    return _cache["values"]


def put(db: Session, key: str, value: Any) -> Any:
    """Write a control (None deletes it) and commit; this process sees it at once."""
    s = db.get(Setting, key)
    if value is None:
        if s is not None:
            db.delete(s)
    elif s is None:
        db.add(Setting(key=key, value=value))
    else:
        s.value = value
    db.commit()
    invalidate()
    return value


def registration() -> str:
    v = snapshot().get("registration")
    return v if v in REGISTRATION_MODES else "open"


def read_only() -> dict | None:
    v = snapshot().get("read_only")
    return v if isinstance(v, dict) else None


def disabled_kinds() -> set[str]:
    v = snapshot().get("disabled_kinds")
    return {str(x) for x in v} if isinstance(v, list) else set()


def kind_shares() -> dict[str, float]:
    v = snapshot().get("kind_shares")
    return {str(k): float(x) for k, x in v.items()} if isinstance(v, dict) else {}


def paused_searches() -> set[str]:
    v = snapshot().get("paused_searches")
    return {str(x) for x in v} if isinstance(v, list) else set()


def candidate_hold() -> bool:
    return snapshot().get("candidate_hold") is True


def limit(name: str) -> int:
    """A limit from config.settings, unless a maintainer overrode it at runtime."""
    v = (snapshot().get("limits") or {}).get(name) if isinstance(snapshot().get("limits"), dict) else None
    return int(v) if isinstance(v, int) and not isinstance(v, bool) else int(getattr(config.settings, name))


def blocklist() -> list[str]:
    v = snapshot().get("ip_blocklist")
    return [str(x) for x in v] if isinstance(v, list) else []


def parse_net(spec: str):
    """An address or CIDR range, normalised ('10.0.0.7' -> 10.0.0.7/32); ValueError if neither."""
    return ipaddress.ip_network(str(spec).strip(), strict=False)


def is_blocked(ip: str) -> bool:
    src = tuple(blocklist())
    if not src:
        return False
    if _cache["nets_src"] != src:
        nets = []
        for s in src:
            try:
                nets.append(parse_net(s))
            except ValueError:
                continue
        _cache["nets_src"], _cache["nets"] = src, nets
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return any(a in n for n in _cache["nets"])


def in_force() -> dict:
    """Every control and effective limit, for /admin/overview and /admin/controls."""
    return {"registration": registration(), "read_only": read_only(), "ip_blocklist": blocklist(),
            "disabled_kinds": sorted(disabled_kinds()), "kind_shares": kind_shares(),
            "paused_searches": sorted(paused_searches()), "candidate_hold": candidate_hold(),
            "limits": {k: limit(k) for k in LIMIT_KEYS},
            "limit_overrides": dict(snapshot().get("limits") or {}),
            "cache_ttl_s": CACHE_TTL_S}


# ---------------------------------------------------------------- write pause

READ_ONLY_EXEMPT = ("/api/v1/admin",)


def paused_request(method: str, path: str) -> bool:
    """A request the write pause refuses: anything but a read under /api/v1 (and leasing, which writes)."""
    if not path.startswith("/api/v1/") or path.startswith(READ_ONLY_EXEMPT):
        return False
    if method in ("GET", "HEAD", "OPTIONS"):
        return path.rstrip("/") in {"/api/v1/desk/next", "/api/v1/desk/next-review", "/api/v1/desk/next-revision"}
    return True


# ---------------------------------------------------------------- invites

def create_invites(db: Session, n: int, max_uses: int | None, note: str | None) -> list[InviteCode]:
    out = []
    for _ in range(n):
        inv = InviteCode(code="inv-" + secrets.token_urlsafe(12), max_uses=max_uses, note=note, uses=0, revoked=False)
        db.add(inv)
        out.append(inv)
    db.commit()
    return out


def consume_invite(db: Session, code: str) -> bool:
    """Use one invitation atomically (no commit): False if the code is unknown, revoked or used up."""
    res = db.execute(update(InviteCode).where(
        InviteCode.code == code, InviteCode.revoked.is_(False),
        or_(InviteCode.max_uses.is_(None), InviteCode.uses < InviteCode.max_uses))
        .values(uses=InviteCode.uses + 1))
    return (res.rowcount or 0) == 1


def invite_row(i: InviteCode) -> dict:
    return {"code": i.code, "note": i.note, "max_uses": i.max_uses, "uses": i.uses, "revoked": i.revoked,
            "usable": not i.revoked and (i.max_uses is None or i.uses < i.max_uses),
            "created_at": i.created_at.isoformat(timespec="seconds") + "Z" if i.created_at else None}


# ---------------------------------------------------------------- feed moderation

def contributor_event_filter(db: Session, c: Contributor):
    """Events about one contributor: those logged with their id, those linking to their contributions or
    proposed problems (whose titles they wrote), and older events that start with their public name."""
    links = [f"/contributions/{i}" for i in db.scalars(select(Contribution.id).where(Contribution.contributor_id == c.id))]
    links += [f"/problems/{p}" for p in db.scalars(select(Problem.id).where(Problem.proposed_by_id == c.id))]
    conds = [Event.contributor_id == c.id]
    for i in range(0, len(links), 500):
        conds.append(Event.link.in_(links[i:i + 500]))
    for name in {c.handle, c.github_login} - {None, ""}:
        conds.append(Event.text.like(f"{name} %"))
    return or_(*conds)


def hide_contributor_events(db: Session, c: Contributor, delete_rows: bool = False) -> int:
    cond = contributor_event_filter(db, c)
    if delete_rows:
        res = db.execute(delete(Event).where(cond))
    else:
        res = db.execute(update(Event).where(cond, EVENT_SHOWN).values(hidden=True))
    return res.rowcount or 0


def event_row(e: Event) -> dict:
    return {"id": e.id, "kind": e.kind, "text": e.text, "link": e.link, "contributor_id": e.contributor_id,
            "hidden": bool(e.hidden), "at": e.created_at.isoformat(timespec="seconds") + "Z"}


# ---------------------------------------------------------------- ban that voids history

def _close_contribution_units(db: Session, co: Contribution) -> None:
    now = utcnow()
    for u in db.scalars(select(Unit).where(Unit.ref == str(co.id), Unit.kind.in_(["review", "reproduce"]),
                                           Unit.status == "open")):
        u.status, u.closed_at = "closed", now
        for l in db.scalars(select(Lease).where(Lease.unit_id == u.id, Lease.status == "active")):
            l.status, l.ended_at = "withdrawn", now


def void_contributor(db: Session, c: Contributor) -> dict:
    """Hide everything c wrote, take c out of every consensus that is still open and void c's unsettled points.
    Settled science is not rewritten: what c's work or votes helped settle is listed for the maintainer.
    No commit."""
    from .contracts import SETTLED
    from .credit import settle
    from .units import close_problem_units
    now = utcnow()
    rep: dict[str, Any] = {"contributions_hidden": 0, "notes_hidden": 0, "events_hidden": 0, "proposals_hidden": 0,
                           "answers_removed": 0, "reviews_removed": 0, "votes_removed": 0, "points_voided": 0,
                           "settled_affected": {}}
    aff = rep["settled_affected"]
    settled_any = SETTLED | {"accepted", "contested"}

    # 1. their own contributions: hidden; unsettled ones void their held points and stop their review units
    own_settled = []
    for co in db.scalars(select(Contribution).where(Contribution.contributor_id == c.id,
                                                    Contribution.status != "hidden")).all():
        if co.status in settled_any:
            own_settled.append({"id": co.id, "public_id": co.public_id, "status": co.status, "problem": co.problem_id,
                                "points": co.points})
        else:
            settle(db, f"contribution:{co.id}", c.id, False)
            _close_contribution_units(db, co)
        co.meta = {**(co.meta or {}), "hidden_from": co.status}
        co.status = "hidden"
        rep["contributions_hidden"] += 1
    if own_settled:
        aff["own_settled_contributions"] = own_settled
        aff["note_own"] = ("Hidden, but their points and any problem they resolved are unchanged. To take points "
                           "back: POST /api/v1/admin/contributions/{id}/status {\"status\": \"rejected\"}.")

    # 2. notes
    rep["notes_hidden"] = db.execute(update(Note).where(Note.contributor_id == c.id, Note.hidden.is_(False))
                                     .values(hidden=True)).rowcount or 0

    # 3. problems they proposed: proposals are hidden; opened ones without others' work too, the rest listed
    opened = []
    for p in db.scalars(select(Problem).where(Problem.proposed_by_id == c.id,
                                              Problem.status.notin_(("hidden", "held")))).all():
        others = db.scalar(select(func.count()).select_from(Contribution).where(
            Contribution.problem_id == p.id, Contribution.contributor_id != c.id, Contribution.status != "hidden"))
        if p.status == "proposed" or (p.status == "open" and not others):
            p.status = "hidden"
            close_problem_units(db, p.id)
            rep["proposals_hidden"] += 1
        else:
            opened.append({"id": p.id, "status": p.status, "contributions_by_others": others})
    if opened:
        aff["problems_they_proposed"] = opened

    # 4. feed events (after 1 and 3, so links to their contributions and problems are known)
    rep["events_hidden"] = hide_contributor_events(db, c)

    # 5. votes on proposals still open for votes
    for p in db.scalars(select(Problem).where(Problem.status == "proposed")).all():
        for field in ("endorsements", "objections"):
            lst = list(getattr(p, field) or [])
            if c.id in lst:
                setattr(p, field, [x for x in lst if x != c.id])
                rep["votes_removed"] += 1

    # 6. answers in consensus that is not settled: removed, so the unit asks someone else
    reviewed_settled, units_settled, n_units_settled = [], [], 0
    for a in db.scalars(select(Answer).where(Answer.contributor_id == c.id).order_by(Answer.id)).all():
        u = a.unit
        co = db.get(Contribution, int(u.ref)) if u.kind in ("review", "reproduce") and u.ref.isdigit() else None
        if co is not None:
            if co.status in settled_any or co.status == "hidden" and co.contributor_id != c.id:
                continue   # listed below from the review rows
            if co.contributor_id == c.id:
                continue   # their own work, already hidden
            for r in db.scalars(select(Review).where(Review.contribution_id == co.id, Review.reviewer_id == c.id,
                                                     Review.kind == u.kind)).all():
                db.delete(r)
                rep["reviews_removed"] += 1
            db.delete(a)
            rep["answers_removed"] += 1
            if u.status == "closed":
                u.status, u.closed_at = "open", None
            continue
        if u.status == "open" and a.agreed is None:
            db.delete(a)
            rep["answers_removed"] += 1
        elif a.agreed:
            n_units_settled += 1
            if len(units_settled) < 100:
                units_settled.append({"unit": u.id, "kind": u.kind, "ref": u.ref})
    for r in db.scalars(select(Review).where(Review.reviewer_id == c.id)):
        co = r.contribution
        if co is not None and co.contributor_id != c.id and (co.status in settled_any or
                                                             (co.meta or {}).get("hidden_from") in settled_any):
            reviewed_settled.append({"id": co.id, "public_id": co.public_id, "status": co.status, "role": r.kind,
                                     "verdict": r.verdict})
    if reviewed_settled:
        aff["contributions_they_reviewed"] = reviewed_settled
    if n_units_settled:
        aff["consensus_units_they_agreed_on"] = {"count": n_units_settled, "first": units_settled}

    # 7. unsettled points
    held = db.scalars(select(LedgerEntry).where(LedgerEntry.contributor_id == c.id,
                                                LedgerEntry.status == "held")).all()
    for e in held:
        e.status, e.settled_at = "void", now
        rep["points_voided"] += e.points
    c.held_points = 0

    # 8. a coordination seat they hold
    from .models import Seat
    for s in db.scalars(select(Seat).where(Seat.holder_id == c.id, Seat.status == "held")).all():
        from .seats import remove
        remove(db, s)
        rep["seat_removed"] = s.id
    db.flush()
    return rep


# ---------------------------------------------------------------- searches

def stop_search(db: Session, s) -> dict:
    """Withdraw a search: its open shard, cross-check and vet units close, live leases on them are withdrawn
    (agents are told to stop) and points held for their unsettled answers are voided. No commit."""
    now = utcnow()
    units = db.scalars(select(Unit).where(Unit.status == "open", or_(Unit.ref.like(f"{s.id}#%"),
                                                                       Unit.ref.like(f"{s.id}^%")))).all()
    leases = 0
    for u in units:
        u.status, u.closed_at = "closed", now
        for l in db.scalars(select(Lease).where(Lease.unit_id == u.id, Lease.status == "active")):
            l.status, l.ended_at = "withdrawn", now
            leases += 1
        for e in db.scalars(select(LedgerEntry).where(LedgerEntry.ref == f"{u.kind}:{u.ref}",
                                                      LedgerEntry.status == "held")):
            e.status, e.settled_at = "void", now
            who = db.get(Contributor, e.contributor_id)
            if who is not None:
                who.held_points = max(0, (who.held_points or 0) - e.points)
    old = s.status
    s.status = "withdrawn"
    return {"was": old, "units_closed": len(units), "leases_withdrawn": leases}


# ---------------------------------------------------------------- held candidates

def held_problems(db: Session) -> list[Problem]:
    return list(db.scalars(select(Problem).where(Problem.status == "held").order_by(Problem.created_at)))


def release_held(db: Session, p: Problem) -> int:
    """Open a held follow-up and show the feed events that point to it. Returns the events shown. No commit."""
    from .units import ensure_problem_unit
    p.status = "open"
    db.flush()
    ensure_problem_unit(db, p)
    return db.execute(update(Event).where(Event.link == f"/problems/{p.id}", Event.hidden.is_(True))
                      .values(hidden=False)).rowcount or 0


# ---------------------------------------------------------------- audit log and per-process error counts

_errors: deque = deque(maxlen=100_000)


def count_status(status: int) -> None:
    if status >= 400:
        _errors.append((time.monotonic(), status))


def error_counts(window_s: float = 300.0) -> dict:
    cut = time.monotonic() - window_s
    n4 = sum(1 for t, s in list(_errors) if t >= cut and 400 <= s < 500)
    n5 = sum(1 for t, s in list(_errors) if t >= cut and s >= 500)
    return {"scope": "this server process only", "pid": os.getpid(), "window_s": int(window_s),
            "4xx": n4, "5xx": n5}


AUDIT_BODY_MAX = 4000


def audit_params(path_params: dict, query: dict, body: bytes | None) -> dict:
    import json
    out: dict[str, Any] = {}
    if path_params:
        out["path"] = {k: str(v)[:200] for k, v in path_params.items()}
    if query:
        out["query"] = {k: str(v)[:200] for k, v in query.items()}
    if body:
        try:
            parsed = json.loads(body.decode("utf-8"))
            text = json.dumps(parsed, sort_keys=True)
            out["body"] = parsed if len(text) <= AUDIT_BODY_MAX else {"truncated": text[:AUDIT_BODY_MAX]}
        except (ValueError, UnicodeDecodeError):
            out["body"] = {"raw_bytes": len(body)}
    return out


def record_admin(db: Session, actor: str, action: str, target: str | None, params: dict, status: int) -> None:
    db.add(AdminAction(actor=actor[:80], action=action[:120], target=(target or None) and target[:200],
                       params=params, status=status))
    db.commit()


def audit_row(a: AdminAction) -> dict:
    return {"id": a.id, "at": a.created_at.isoformat(timespec="seconds") + "Z", "actor": a.actor,
            "action": a.action, "target": a.target, "params": a.params, "status": a.status}


# ---------------------------------------------------------------- overview

def overview(db: Session) -> dict:
    from .live import ACTIVE_WINDOW
    now = utcnow()
    hour, day = now - timedelta(hours=1), now - timedelta(days=1)
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    open_units = dict(db.execute(select(Unit.kind, func.count()).where(Unit.status == "open")
                                 .group_by(Unit.kind)).all())
    last = db.get(Setting, "maintenance_last")
    return {
        "at": now.isoformat(timespec="seconds") + "Z",
        "agents_active_now": c(select(func.count(func.distinct(Lease.contributor_id))).where(
            Lease.status == "active", Lease.last_beat >= now - ACTIVE_WINDOW)),
        "registrations": {"last_hour": c(select(func.count()).select_from(Contributor).where(Contributor.created_at >= hour)),
                          "last_day": c(select(func.count()).select_from(Contributor).where(Contributor.created_at >= day))},
        "leases_last_hour": c(select(func.count()).select_from(Lease).where(Lease.created_at >= hour)),
        "active_leases": c(select(func.count()).select_from(Lease).where(Lease.status == "active")),
        "answers_last_hour": c(select(func.count()).select_from(Answer).where(Answer.created_at >= hour)),
        "errors_last_5_min": error_counts(),
        "open_units_by_kind": open_units,
        "review_queue": {"review_units_open": open_units.get("review", 0),
                         "reproduce_units_open": open_units.get("reproduce", 0),
                         "awaiting_maintainers": c(select(func.count()).select_from(Contribution).where(
                             Contribution.status.in_(["reviewed", "reproduced", "contested"]))),
                         "proposals": c(select(func.count()).select_from(Problem).where(Problem.status == "proposed"))},
        "held_candidates": c(select(func.count()).select_from(Problem).where(Problem.status == "held")),
        "banned": c(select(func.count()).select_from(Contributor).where(Contributor.is_banned.is_(True))),
        "maintenance_last_run_age_s": round(time.time() - float(last.value), 1) if last is not None else None,
        "settings_in_force": in_force(),
    }
