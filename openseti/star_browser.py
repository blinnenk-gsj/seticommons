"""Read-only views of the nearby-target catalogue and its desk tasks."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import math
import re
import unicodedata
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session, contains_eager, load_only

from . import controls, desk, firsts, sky, targets as tg, tracks
from .contracts import SETTLED_POSITIVE
from .models import Contribution, Contributor, Problem, Unit, utcnow
from .units import LIVE_STATUSES
from .visibility import public

PAGE_SIZE = 20
STATES = {
    "open": "Open", "working": "In progress", "review": "In review", "done": "Done",
    "step": "Step shared", "revise": "Revision", "contested": "Contested", "closed": "Closed",
    "paused": "Paused",
}
DISTANCES = {"": "All distances", "5": "Up to 5 pc", "10": "Up to 10 pc", "beyond": "Beyond 10 pc"}
SORTS = {"": "Nearest first", "far": "Farthest first", "name": "Name A–Z"}
# SIMBAD abbreviations are retained separately. Also accept plain English
# spellings of the Greek letters in the existing Bayer display names.
_GREEK = str.maketrans(dict(zip(
    "αβγδεζηθικλμνξοπρστυφχψω",
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega".split(),
    strict=True,
)))


def _normal(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold()).translate(_GREEK)
    # Keep catalogue decimals and coordinate signs. GJ 54.1 is not GJ 541.
    return "".join(ch for i, ch in enumerate(text) if ch.isalnum()
                   or (ch in ".+-" and i and text[i-1].isdigit() and text[i+1:i+2].isdigit()))


def _fields(star: dict) -> dict:
    # Only static CSV fields are shared. A reseed that changes a value gets a different key.
    return _catalogue_fields(tuple(star.items()))


@lru_cache(maxsize=1024)
def _catalogue_fields(fields: tuple) -> dict:
    star = dict(fields)
    f = tg.star_fields(star)
    name = sky.NAMES.get(star.get("common_name"), f["name"])
    names = [f["name"], star.get("simbad"), star.get("gliese"), "HIP " + star["hip"] if star.get("hip") else None]
    aliases = list(dict.fromkeys(tg.display_name(n.strip()) for n in names if n))
    try:
        pc = float(star.get("distance_pc"))
        if not math.isfinite(pc) or pc <= 0:
            pc = None
    except (ValueError, TypeError):
        pc = None
    searchable = [name, *aliases, star.get("common_name"), star.get("simbad")]
    return {**f, "name": name, "aliases": [n for n in aliases if n != name],
            "names": tuple(map(_normal, filter(None, searchable))),
            "pc": pc, "ly": f"{pc * 3.26156:.2f}" if pc else None}


def _matches(star: dict, f: dict, q: str) -> bool:
    if not q:
        return True
    key = _normal(q)
    if not key:
        return False
    if key.isdigit() or key.startswith("gaia"):
        return key in {f["sid"], "gaia" + f["sid"], "gaiadr4" + f["sid"]}
    if key.startswith("hip"):
        return bool(star.get("hip")) and key == _normal("hip" + star["hip"])
    if star.get("gliese"):
        # Match the same catalogue number, including components, with or without spacing.
        key = re.sub(r"^(?:gliese|gl)(?=\d)", "gj", key)
        if key.startswith("gj"):
            return re.match(re.escape(key) + r"(?![\d.])", _normal(star["gliese"])) is not None
    bayer = re.sub(r"centauri(?=[abc]?$)", "cen", key)
    bayer = re.sub(r"indi(?=(?:a|ba|bb)?$)", "ind", bayer)
    return any(key in name or bayer in name for name in f["names"])


def _state(status: str, leased: bool, activity: set[str], ready: bool) -> str:
    if status == "closed":
        return "closed"
    if status == "resolved":
        return "done"
    if leased:
        return "working"
    for pending, label in (("contested", "contested"), ("submitted", "review"), ("revise", "revise")):
        if pending in activity:
            return label
    if SETTLED_POSITIVE.intersection(activity):
        return "step"
    return "open" if ready else "paused"


def _grid(db: Session, *, problems=None, history=None) -> dict:
    """Public tasks keyed by source then family. Do not count expired leases or withdrawn work."""
    ids = [p.id for p in problems] if problems is not None else None
    if ids == []:
        return {}
    live, held = tracks.free_slots(utcnow())
    paused = (not desk.accepting(db) or controls.read_only() or "problem" in controls.disabled_kinds()
              or controls.kind_shares().get("problem", 1) <= 0)
    units = (select(Unit.ref, held, Unit.max_concurrent, desk._result_slot_open(None))
             .outerjoin(live, live.c.uid == Unit.id)
             .where(Unit.kind == "problem", Unit.status == "open",
                    Unit.ref.in_(ids) if ids is not None else Unit.ref.like("t-%")))
    busy, ready = set(), set()
    for ref, n, capacity, slot in db.execute(units):
        if n:
            busy.add(ref)
        if not paused and n < capacity and slot:
            ready.add(ref)
    activity = defaultdict(set)
    if problems is None:
        statuses = (select(Contribution.problem_id, Contribution.status)
                    .join(Contributor, Contributor.id == Contribution.contributor_id)
                    .where(public(db).contribution, Contribution.status.in_(LIVE_STATUSES),
                           Contributor.is_banned.is_(False), Contribution.problem_id.like("t-%")))
        for ref, status in db.execute(statuses):
            activity[ref].add(status)
        rows = db.execute(select(Problem.id, Problem.status).where(
            public(db).problem, tg.TARGET, Problem.proposed_by_id.is_(None),
            Problem.status.in_(("open", "resolved", "closed"))))
    else:
        # The single-star view already fetched the public tasks and their submission history.
        for c in history:
            if c.status in LIVE_STATUSES:
                activity[c.problem_id].add(c.status)
        rows = ((p.id, p.status) for p in problems)
    grid = defaultdict(dict)
    for pid, status in rows:
        fid, star_id = tg.split_id(pid)
        state = _state(status, pid in busy, activity[pid], pid in ready)
        grid[star_id][fid] = {"id": pid, "state": state, "label": STATES[state],
                              "available": pid in ready and state in ("open", "step")}
    return grid


def _add_credit(db: Session, grid: dict) -> tuple[dict, list]:
    """Use the same public firsts as the leaderboard. One query, even when every task has a result."""
    ranks = firsts._ranked(db, targets=True).subquery()
    query = (select(Contribution.problem_id, Contribution.id, Contribution.outputs, Contributor)
             .join(ranks, ranks.c.contribution_id == Contribution.id)
             .join(Contributor, Contributor.id == Contribution.contributor_id)
             .options(load_only(Contributor.handle, Contributor.github_login, Contributor.display_name)))
    records = {}
    counts = Counter()
    for pid, cid, outputs, contributor in db.execute(query):
        counts[contributor] += 1
        by = contributor.public_name
        fid, sid = tg.split_id(pid)
        cell = grid.get(sid, {}).get(fid)
        if not cell or cell["state"] != "done":
            continue
        cell["by"] = by
        mark = (tg.family(fid) or {}).get("record")
        if not mark or not tg.star(sid):
            continue
        value = next((o.get("value") for o in outputs or [] if o.get("name") == mark["output"]), None)
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(value) or value <= 0:
            continue
        prev = records.get(fid)
        if not prev or (value > prev["value"] if mark.get("best") == "max" else value < prev["value"]):
            records[fid] = {"value": value, "by": by, "cid": cid, "name": _fields(tg.star(sid))["name"]}
    leaders = sorted(counts.items(), key=lambda item: (-item[1], item[0].id))[:10]
    return records, leaders


def _within(pc: float | None, distance: str) -> bool:
    if not distance:
        return True
    return pc is not None and (pc > 10 if distance == "beyond" else pc <= int(distance))


def catalogue(db: Session, q: str, family: str, status: str, distance: str, sort: str, page_n: int) -> dict:
    families = sorted(tg.families(), key=lambda fam: fam.get("score") or 25)
    fam = tg.family(family)
    q = q.strip()[:120]
    distance = distance if distance in DISTANCES else ""
    status = status if status in STATES else ""
    sort = sort if sort in SORTS else ""
    columns = [fam] if fam else families
    grid = _grid(db)
    records, leaders = _add_credit(db, grid)
    totals, progress, counts = Counter(), defaultdict(Counter), Counter()
    bins = [0] * 11
    rows = []
    for sid, star in tg.stars().items():
        f = _fields(star)
        pc = f["pc"]
        if pc:
            bins[min(10, math.ceil(pc) - 1)] += 1
        cells = grid.get(sid, {})
        for item in families:
            cell = cells.get(item["id"])
            if cell:
                totals[cell["state"]] += 1
                progress[item["id"]][cell["state"]] += 1
        if not _matches(star, f, q):
            continue
        visible = [cells[c["id"]] for c in columns if c["id"] in cells]
        if (fam and not visible) or (status and not any(c["state"] == status for c in visible)):
            continue
        for band in DISTANCES:
            if _within(pc, band):
                counts[band] += 1
        if _within(pc, distance):
            secondary = next(iter(f["aliases"]), "")
            if q:
                key = _normal(q)
                if key.isdigit() or key.startswith("gaia"):
                    secondary = "Gaia DR4 " + sid
                else:
                    secondary = next((a for a in f["aliases"] if key in _normal(a)), secondary)
            rows.append({"f": f, "cells": cells, "secondary": secondary})
    if sort == "name":
        rows.sort(key=lambda r: r["f"]["name"].casefold())
    else:
        sign = -1 if sort == "far" else 1
        rows.sort(key=lambda r: sign * r["f"]["pc"] if r["f"]["pc"] else math.inf)
    pages = max(1, math.ceil(len(rows) / PAGE_SIZE))
    page_n = max(1, min(pages, page_n))
    start = (page_n - 1) * PAGE_SIZE
    args = {"q": q, "family": fam["id"] if fam else "", "status": status, "sort": sort, "distance": distance}

    def url(**changes) -> str:
        params = urlencode({k: v for k, v in {**args, **changes}.items() if v})
        return "/stars" + ("?" + params if params else "") + "#catalogue"

    return dict(filters=args, families=families, family=fam, columns=columns, totals=totals, records=records,
                states=STATES, distances=DISTANCES, sorts=SORTS, progress=progress, counts=counts,
                n_stars=len(tg.stars()), bins=bins, max_bin=max(bins) or 1, url=url, leaders=leaders,
                rows=rows[start:start + PAGE_SIZE], start=start, total=len(rows), page_n=page_n, pages=pages)


def _surveys(sid: str) -> list[dict]:
    """Interpret provisional ledger flags only as source matches, never as confirmed searches."""
    row = tg.laser_coverage().get(sid)
    if not row:
        return []
    refs = {"reines2002optical": "Reines & Marcy (2002)", "tellis2017search": "Tellis & Marcy (2017)",
            "fields2025star": "Fields & Goodman (2025)"}
    matches = []
    for ref, label in refs.items():
        status = row.get(ref) or "unknown"
        if status not in ("searched", "possibly searched", "probably searched", "not searched"):
            match = "Unverified identification"
        elif ref == "tellis2017search":
            n = row.get("tellis2017_hires_exposures")
            match = f"{n} nearby HIRES exposure{'s' if n != '1' else ''}" if n else "Unknown exposure count"
        else:
            match = "No source-list match" if status == "not searched" else "Source-list match"
        matches.append({"id": ref, "label": label, "match": match, "basis": row.get(tg.LASER_SURVEYS[ref])})
    return matches


def detail(db: Session, star: dict, family: str) -> dict:
    from . import share
    from .contracts import audit_pending
    from .vetting import public_unresolved
    sid = star["source_id"]
    rows = [r for r in tg.star_tasks(db, sid) if r["problem"].proposed_by_id is None
            and r["problem"].status in ("open", "resolved", "closed")]
    problems = [r["problem"] for r in rows]
    ids = [p.id for p in problems]
    contribs = db.scalars(select(Contribution)
                          .join(Contributor, Contributor.id == Contribution.contributor_id)
                          .options(load_only(Contribution.problem_id, Contribution.title, Contribution.status,
                                             Contribution.kind, Contribution.created_at),
                                   contains_eager(Contribution.contributor).load_only(
                                       Contributor.handle, Contributor.github_login))
                          .where(Contribution.problem_id.in_(ids), public(db).contribution,
                                 Contributor.is_banned.is_(False)).order_by(Contribution.id.desc())).all() if ids else []
    states = _grid(db, problems=problems, history=contribs).get(sid, {})
    tasks = []
    for row in rows:
        fid, p = row["family"]["id"], row["problem"]
        if fid not in states:
            continue
        link = None
        if row["first"] and not audit_pending(db, row["first"]["contribution"]):
            link = share.star_link(row["first"]["contribution"], sid)
        tasks.append({**row, **states[fid], "share": link})
    tasks.sort(key=lambda t: (t["family"]["id"] != family, t["problem"].score or 25))
    chart = sky.chart()
    point = next((s for s in chart["stars"] if s["id"] == sid), None)
    flash = tg.family("flash")
    g_cut = flash.get("only", {}).get("g_max") if flash and not tg.applies(flash, star) else None
    return dict(f=_fields(star), tasks=tasks, contribs=contribs, chart=chart, point=point,
                g_cut=g_cut, radio=tg.radio_record(sid) if "radio" in states else None,
                surveys=_surveys(sid) if "laser" in states else [],
                unresolved=public_unresolved(db, problem_ids=ids, limit=50))
