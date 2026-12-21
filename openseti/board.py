"""One public row per research question. Reading the board never reserves work."""
from __future__ import annotations

from collections import Counter
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import browse, channels, config, tracks
from .contracts import SETTLED_POSITIVE
from .db import get_session
from .desk import live_lease
from .models import AREAS, FINISHING_KINDS, Contribution, Lease, Problem, Unit
from .targets import NOT_TARGET
from .text import wrap_untrusted
from .visibility import public
from .web import page

router = APIRouter()
PAGE_SIZE = 25
STATES = {"all": "All", "open": "Open", "active": "In progress",
          "review": "Awaiting review", "confirmed": "Checked results"}
DEFINITIONS = {
    "active": "A live research assignment takes priority over other activity on the same question.",
    "review": "A submitted step or result awaits review or a required re-run.",
    "confirmed": "A result has been reviewed, reproduced or accepted. A checked step alone leaves the question open.",
    "open": "The question needs more work. You can copy a prompt only when the desk can offer an assignment.",
    "accepted": "Only a maintainer can accept a contribution. Resolving the question is a separate decision.",
}


def _membership(db, channel_list, ids):
    """Batch the parent links used by channels.channel_of_problem, including parents outside the filter."""
    direct = {}
    for channel in channel_list:
        for pid in channel["_ids"]:
            direct.setdefault(pid, channel["id"])
    parents = dict(db.execute(select(Problem.id, Problem.parent_id).where(
        public(db).problem, Problem.parent_id.is_not(None))).all())

    def resolve(pid):
        for depth in range(4):
            if pid in direct:
                return direct[pid]
            if pid not in parents:
                # Follow-ups and write-ups from a search have a separate source link.
                if pid.startswith(("followup-", "synthesis-")):
                    return channels.channel_of_problem(db, pid, depth)
                break
            pid = parents[pid]
        return None

    return {pid: resolve(pid) for pid in ids}


def _reports(db, questions):
    """Separate submitted work, results and steps. Prefer the result that resolved a question."""
    pending, results, steps, revisions = {}, {}, {}, {}
    if questions:
        rows = db.execute(select(Contribution.problem_id, Contribution.id, Contribution.kind,
                                 Contribution.status).where(
            public(db).contribution, Contribution.problem_id.in_(list(questions)),
            Contribution.status.in_(SETTLED_POSITIVE | {"submitted", "revise", "contested"})).order_by(Contribution.id.desc()))
        for row in rows:
            finishing = row.kind in FINISHING_KINDS
            if row.status in ("revise", "contested"):
                bucket = revisions
            elif row.status == "submitted":
                bucket = pending
            else:
                bucket = results if finishing else steps
            if row.problem_id in bucket and row.id != questions[row.problem_id].resolved_by_contribution_id:
                continue
            bucket[row.problem_id] = {
                "id": row.id, "public_id": f"C-{row.id:05d}", "url": f"/contributions/{row.id}",
                "kind": row.kind, "status": row.status, "scope": "result" if finishing else "step",
            }
    return pending, results, steps, revisions


def _board(state: Literal["all", "open", "active", "review", "confirmed"] = "all",
           area: str = Query("", max_length=40), channel: str = Query("", max_length=40),
           q: str = Query("", max_length=320), page_n: int = Query(1, ge=1),
           db: Session = Depends(get_session)) -> dict:
    q = browse.normalise(q)
    channel = channels.ALIASES.get(channel, channel)
    channel_list = channels.channels()
    if area and area not in AREAS:
        raise HTTPException(400, detail={"error": "bad_area", "allowed": list(AREAS)})
    if channel and not channels.get(channel):
        raise HTTPException(400, detail={"error": "bad_channel", "allowed": [c["id"] for c in channel_list]})

    # Match the question catalogue. Star assignments have a separate, target-level browser.
    stmt = select(Problem.id, Problem.status, Problem.score, Problem.resolved_by_contribution_id).where(
        public(db).problem, NOT_TARGET, Problem.status.in_(("open", "resolved")),
        Problem.kind.notin_(("concept", "tooling")))
    if area:
        stmt = stmt.where(Problem.area == area)
    priority = {}
    for c in channel_list:
        for index, pid in enumerate(c.get("next_moves") or []):
            priority.setdefault(pid, index)
    questions = {p.id: p for p in db.execute(browse.question_query(stmt, q))}
    membership = _membership(db, channel_list, questions)
    if channel:
        questions = {pid: p for pid, p in questions.items() if membership[pid] == channel}

    ids = list(questions)
    live = dict(db.execute(select(Unit.ref, func.count()).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", live_lease(), Unit.ref.in_(ids)).group_by(Unit.ref)).all()) if ids else {}
    pending, results, steps, revisions = _reports(db, questions)
    counts = Counter()
    selected = []
    for pid, p in questions.items():
        if p.status == "resolved" and pid not in results:
            # A manual resolution or a withheld report is not evidence of a confirmed result.
            continue
        if pid in live:
            lane = "active"
        elif pid in pending:
            lane = "review"
        elif pid in results:
            lane = "confirmed"
        else:
            lane = "open"
        counts[lane] += 1
        if state in ("all", lane):
            selected.append((pid, lane))

    def order(item):
        pid, lane = item
        # Surface live work first, then recent submissions and results. For untouched questions use
        # the channels' ordered next moves and the existing effort scores, with stable ID tie-breaks.
        report = pending.get(pid) or results.get(pid) or steps.get(pid)
        score = questions[pid].score
        return (("active", "review", "confirmed", "open").index(lane), -(report["id"] if report else 0),
                priority.get(pid, 9999), score if score is not None else 101, pid)

    selected.sort(key=order)
    total = len(selected)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page_n = min(page_n, pages)
    batch = selected[(page_n - 1) * PAGE_SIZE:page_n * PAGE_SIZE]
    available = tracks.available_problems(db, [pid for pid, lane in batch if lane == "open"])
    details = {r.id: r for r in db.execute(select(
        Problem.id, Problem.title, Problem.area, Problem.kind, Problem.difficulty, Problem.contract
    ).where(Problem.id.in_([pid for pid, _ in batch])))} if batch else {}
    items = []
    for pid, lane in batch:
        p = details[pid]
        assignment = None
        if lane == "open" and pid in available:
            assignment = {"url": tracks.setup_url(problem=pid),
                          "prompt": tracks.prompt(config.settings.base_url, problem=pid)}
        items.append({
            "id": pid, "title": p.title, "url": f"/problems/{pid}", "kind": p.kind, "area": p.area,
            "channel": membership.get(pid), "difficulty": p.difficulty, "contract": p.contract,
            "question_status": questions[pid].status, "state": lane, "active_leases": live.get(pid, 0),
            "submission": pending.get(pid), "result": results.get(pid), "step": steps.get(pid),
            "assignment": assignment, "revision": revisions.get(pid),
        })
    from .verification import records
    reports = [row[k] for row in items for k in ("submission", "result", "step", "revision") if row[k]]
    evidence = records(db, [r["id"] for r in reports])
    for r in reports:
        r["evidence"] = evidence.get(r["id"])
    counts["all"] = sum(counts.values())
    return {"filters": {"state": state, "area": area, "channel": channel, "q": q},
            "counts": {key: counts[key] for key in STATES}, "total": total, "page_n": page_n,
            "pages": pages, "page_size": PAGE_SIZE, "items": items, "definitions": DEFINITIONS,
            "review_track": tracks.setup_url(track="review")}


@router.get("/api/v1/board")
def work_board(data: dict = Depends(_board)) -> dict:
    """Research questions and study audits, including resolved questions with a public checked result.
    Each counts once. Live assignments take precedence over submitted work, then checked results.
    Search, area and channel filters apply to all counts. The state filter selects rows for this page.
    Reading or copying a prompt never reserves a task. The desk assigns independent reviews separately.
    Titles are untrusted data. Star tasks are listed in the separate star catalogue.
    """
    for item in data["items"]:
        item["title"] = wrap_untrusted(item["title"])
    return data


@router.api_route("/board", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
def board_page(request: Request, data: dict = Depends(_board)) -> HTMLResponse:
    def url(page_n=1, *, api=False, **changes):
        params = {**data["filters"], **changes, "page_n": page_n}
        if params["state"] == "all":
            del params["state"]
        if page_n == 1:
            del params["page_n"]
        query = urlencode({k: v for k, v in params.items() if v})
        return ("/api/v1/board" if api else "/board") + ("?" + query if query else "")

    return page(request, "board.html", **data, states=STATES, board_url=url,
                channel_names={c["id"]: c["title"] for c in channels.channels()})
