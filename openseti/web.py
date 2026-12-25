"""Server-rendered pages for people."""
from __future__ import annotations

import math
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from markupsafe import Markup
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from xml.sax.saxutils import escape as xml_escape, quoteattr

from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import String, false, func, or_, select
from sqlalchemy.orm import Session

from . import channels as chan
from . import browse, config, findings, github_credit, investigations, pictures, projects, seo, studies, supplement, surveys, tracks
from .desk import live_lease
from .contracts import SETTLED_POSITIVE, STATUS_TEXT
from .db import get_session
from .join import render_join
from .visibility import public
from .models import (
    AREAS, CONTRACTS, FINISHING_KINDS, PAPER_KINDS, Contribution, Contributor, HIDDEN_PROBLEM_STATUSES, Event, Idea, Lease, Note, Paper, PaperRelation, Problem, Review, Unit,
    utcnow,
)

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
router = APIRouter(include_in_schema=False)


def _public_page(path: str):
    """Link readers may check HEAD before fetching HTML. Keep private and stateful routes separate."""
    return router.api_route(path, methods=["GET", "HEAD"], response_class=HTMLResponse)


def _ago(dt: datetime | None) -> str:
    if not dt:
        return ""
    s = (utcnow() - dt).total_seconds()
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{int(s // n)}{unit} ago"
    return "just now"


from .text import render_md  # noqa: E402

def _safe_url(u: str | None) -> str:
    """An href that cannot run script: absolute http(s) URLs and same-site paths pass, anything else is '#'."""
    u = str(u or "").strip()
    if u.lower().startswith(("https://", "http://")):
        return u
    if u.startswith("/") and not u.startswith(("//", "/\\")):
        return u
    return "#"


templates.env.filters["md"] = render_md
templates.env.filters["safe_url"] = _safe_url
templates.env.filters["ago"] = _ago


def _plaintext(s: str | None) -> str:
    import re
    s = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s or "")
    s = re.sub(r"[*_`#>]+", "", s)
    return " ".join(s.split())


templates.env.filters["plaintext"] = _plaintext


def _sci(v) -> Markup:
    """1.4e-16 -> 1.4×10<sup>−16</sup> (numbers between 0.01 and 10000 are printed plainly)."""
    if v is None:
        return Markup("")
    v = float(v)
    if v == 0 or 0.01 <= abs(v) < 1e4:
        return Markup(f"{v:.3g}")
    k = math.floor(math.log10(abs(v)))
    return Markup(f"{v / 10 ** k:.1f}×10<sup>{str(k).replace('-', '−')}</sup>")


templates.env.filters["sci"] = _sci
templates.env.globals.update(PICTURES=pictures.PICTURES, sigil=pictures.sigil, agent_prompt=tracks.prompt, setup_url=tracks.setup_url, AREAS=AREAS,
                             duration=tracks.duration, default_minutes=tracks.DEFAULT_MINUTES,
                             budgets=tracks.BUDGETS, task_limits=tracks.TASK_LIMITS,
                             CONTRACTS=CONTRACTS, STATUS_TEXT=STATUS_TEXT, PAPER_KINDS=PAPER_KINDS)


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    ctx.setdefault("base_url", config.settings.base_url)
    ctx.setdefault("SOURCE_URL", _safe_url(config.settings.source_url) if config.settings.source_url else "")
    from .share import handle
    ctx.setdefault("x_handle", handle())
    from .fieldguide import reading
    ctx["reading_notes"] = reading(name, ctx)
    # Native submit buttons work even inside another form. Emit the hidden
    # forms once at the end of the document, scoped to this render only.
    from urllib.parse import parse_qsl, urlsplit
    presets = {}

    def preset(url):
        target = urlsplit(url)
        if target.scheme or target.netloc or target.path != "/join":
            raise ValueError("Expected a local setup URL")
        if url not in presets:
            presets[url] = (f"preset-{len(presets)}", target.fragment, parse_qsl(target.query))
        return presets[url][0]

    ctx.update(preset=preset, presets=presets)
    ctx.update(seo.metadata(request, name, ctx))
    return templates.TemplateResponse(request, name, ctx)


def render_error(request: Request, code: int) -> HTMLResponse:
    msg = {404: "Not found", 403: "Not allowed", 429: "Too many requests"}.get(code, "Something went wrong")
    return templates.TemplateResponse(request, "error.html", {"code": code, "msg": msg,
                                                              "base_url": config.settings.base_url}, status_code=code)


def _stats(db: Session) -> dict:
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    return {
        "papers": c(select(func.count()).select_from(Paper).where(Paper.status == "verified")),
        "relations": c(select(func.count()).select_from(PaperRelation).where(PaperRelation.status == "accepted")),
        "problems": c(select(func.count()).select_from(Problem).where(Problem.status == "open", Problem.kind != "audit")),
        "audits": c(select(func.count()).select_from(Problem).where(Problem.status == "open", Problem.kind == "audit")),
        "contributions": c(select(func.count()).select_from(Contribution).where(public(db).contribution)),
        "confirmed": c(select(func.count()).select_from(Contribution).where(public(db).contribution,
                                                                            Contribution.status.in_(SETTLED_POSITIVE))),
        "contributors": c(select(func.count()).select_from(Contributor)),
        "active": c(select(func.count()).select_from(Lease).where(live_lease())),
    }


MILESTONES = [10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000]


def _home_activity(db: Session) -> dict:
    """Public activity only. The refresh skips the research index and the sky chart."""
    from .live import agents_now, completed_work

    from .community import counts, notebook, study_reports
    totals = counts(db, outcomes=True)
    return {"measured": {**totals, **completed_work(db), "submitted": totals["total"], "active": len(agents_now(db))},
            "book": notebook(db), "receipts": study_reports(db), "checked_at": utcnow()}


@router.get("/fragments/activity", response_class=HTMLResponse)
def activity_fragment(request: Request, db: Session = Depends(get_session)):
    from .readcache import conditional
    ctx = _home_activity(db)
    # The visible UTC clock has minute precision. Keep the validator stable within that minute.
    ctx["checked_at"] = ctx["checked_at"].replace(second=0, microsecond=0)
    return conditional(request, page(request, "_activity.html", **ctx))


@lru_cache(maxsize=2)
def _home_markers(template, points: tuple) -> Markup:
    """Reuse only identical SVG markers. The key includes every public value and the compiled template."""
    return Markup(template.render(points=points))


def _coverage_record(db):
    return select(Contribution).where(
        Contribution.id == 55, Contribution.problem_id == "study-sn1987a-evidence",
        Contribution.status.in_(SETTLED_POSITIVE), public(db).contribution,
        Contribution.body.contains("217159"), Contribution.body.contains("279614617"),
        Contribution.contributor.has(Contributor.is_banned.is_(False)))


@_public_page("/results/tess-coverage")
def tess_coverage(request: Request, db: Session = Depends(get_session)):
    report = db.scalar(_coverage_record(db))
    if not report:
        raise HTTPException(404)
    bins = [180] * 8 + [48] + [0] * 22 + [1, 180, 180, 179, 180, 180, 180, 173, 180]
    return page(request, "tess_coverage.html", report=report, pending=_audit_pending(db, report), bins=bins)


def _research_prompt(db: Session) -> dict | None:
    """The homepage prompt, offered only while a programme question can be assigned."""
    ids = [pid for p in projects.programmes() for pid in p["steps"]]
    if not tracks.available_problems(db, ids):
        return None
    return {"text": tracks.prompt(config.settings.base_url, track="research", minutes=240, tasks=5),
            "setup": tracks.setup_url(track="research", minutes=240, tasks=5) + "#switch"}


def _record_totals(db: Session, chans: list, programmes: list):
    """Papers, citations, whether the TESS result stands, open questions, then open questions per field and programme."""
    from . import targets as tg
    # These pages need only the research-paper total and accepted citation count.
    # Keep the same treatment of uncategorised works as browse.source_counts.
    papers = select(func.count()).select_from(Paper).where(
        Paper.status == "verified", Paper.context.is_not(True), Paper.kind.is_distinct_from("commentary"))
    citations = select(func.count()).select_from(PaperRelation).where(
        PaperRelation.status == "accepted", PaperRelation.type == "cites")
    return db.execute(select(
        papers.scalar_subquery(), citations.scalar_subquery(), _coverage_record(db).exists(),
        func.count().filter(tg.NOT_TARGET, Problem.kind.notin_(("audit", "concept", "tooling"))),
        *(func.count().filter(Problem.id.in_(ch["_ids"])) for ch in chans),
        *(func.count().filter(Problem.id.in_(project["steps"])) for project in programmes),
    ).select_from(Problem).where(public(db).problem, Problem.status == "open")).one()


@_public_page("/")
def home(request: Request, db: Session = Depends(get_session)):
    from . import focus as fo, sky
    from .channels import channels
    if request.method == "HEAD":
        return _html_head()
    activity, chans = _home_activity(db), channels()
    totals = _record_totals(db, chans, [])
    cases = studies.detail(db, web=True)
    available = tracks.available_problems(db, [s["id"] for case in cases for s in case["steps"]])
    for case in cases:
        case["entry"] = next((s for s in case["steps"] if s["id"] in available), case["steps"][0])
        case["picture"] = pictures.STUDIES.get(case["channel"])
    people = db.scalars(select(Contributor).where(Contributor.is_banned.is_(False), Contributor.points > 0)
                        .order_by(Contributor.points.desc(), Contributor.id).limit(5)).all()
    space = sky.space(db)
    return page(request, "home.html", invite=_research_prompt(db), focus=fo.view(db), found=findings.featured(db, limit=3),
                cases=cases, available=available, people=people, stars=len(space),
                studied=sum(1 for star in space if star[-1]), papers=totals[0], citations=totals[1], questions=totals[3],
                channels=[(ch, count) for ch, count in zip(chans, totals[4:])], programmes=len(projects.programmes()),
                ideas=db.scalar(select(func.count()).select_from(Idea)), **activity)


@router.get("/sky.json")
def sky_json(db: Session = Depends(get_session)):
    """The nearest stars in light-years for the homepage map: x and y in the plane of Earth's equator, z north."""
    from . import sky
    return JSONResponse({"stars": sky.space(db)}, headers={"Cache-Control": "public, max-age=300"})


@_public_page("/findings")
def findings_page(request: Request, area: str | None = None, page_n: int = Query(1, ge=1),
                  db: Session = Depends(get_session)):
    if area is not None and area not in AREAS:
        raise HTTPException(404)
    if request.method == "HEAD":
        return _html_head()
    listing = findings.directory(db, area, page_n)
    if page_n > listing["pages"]:
        raise HTTPException(404)
    return page(request, "findings.html", found=[] if area or page_n > 1 else findings.featured(db),
                listing=listing, area=area, page_n=page_n)


@_public_page("/explore")
def explore(request: Request, db: Session = Depends(get_session)):
    from . import focus as fo, sky
    from .channels import channels
    if request.method == "HEAD":
        return _html_head()
    chans = channels()
    programmes = projects.programmes()
    totals = _record_totals(db, chans, programmes)
    channel_totals = {ch["id"]: count for ch, count in zip(chans, totals[4:])}
    frontiers = [p for p, n in zip(programmes, totals[4 + len(chans):]) if n]
    followups = db.execute(select(Problem.id, Problem.title).where(
        public(db).problem, Problem.id.like("followup-%"), Problem.status == "open")
        .order_by(Problem.id).limit(5)).all()
    activity = _home_activity(db)
    measured = {**activity["measured"], "papers": totals[0], "citations": totals[1], "questions": totals[3]}
    book = activity["book"]
    cases = studies.detail(db, web=True)
    available = tracks.available_problems(db, [s["id"] for case in cases for s in case["steps"]])
    # Only show a copy action for a public, assignable question. Reading a
    # brief (including a deep link) never reserves a slot or requests a lease.
    for case in cases:
        case["entry"] = next((s for s in case["steps"] if s["id"] in available), case["steps"][0])
    featured = next((c for c in cases if c["entry"]["id"] in available), cases[0] if cases else None)
    # A featured question needs labels, not six full previews with example papers and tasks.
    # Retain the queue picker on installations without curated studies.
    if featured and featured["entry"]["id"] in available:
        options, starter = tracks.TRACKS, None
        setup = tracks.setup_url(problem=featured["entry"]["id"])
    else:
        options = tracks.menu(db)
        starter = tracks.starter(db, options)
        setup = tracks.setup_url(track=starter["track"])
    chart = sky.survey_map(db)
    if chart["stars"]:
        # Recompute visibility and reports on every request. A new, withdrawn or
        # moderated report changes the marker key without waiting for a timer.
        points = tuple((s["hx"], s["hy"], s["r"], s["id"], s["name"], s["ly"], s["match"],
                        s["entries"], s["reports"], s["latest"]) for s in reversed(chart["stars"]))
        chart["markers"] = _home_markers(templates.get_template("_sky_points.html"), points)
    return page(request, "explore.html", frontiers=frontiers, sky=chart, tess_result=totals[2], measured=measured, channels=chans,
                channel_totals=channel_totals, cases=cases, available=available, featured=featured,
                followups=followups, focus=fo.current(), options=options, starter=starter,
                book=book, receipts=activity["receipts"], checked_at=activity["checked_at"], setup_href=setup)


def _invitation_card(track: str | None, problem: str | None, selected: dict, minutes: int, tasks: int) -> dict:
    """Identify a shared invitation using only validated selections. Ignore tracking and private parameters."""
    from urllib.parse import urlencode

    params = {}
    if problem:
        params["problem"] = problem
    elif track:
        params["track"] = track
    if tasks != 1 or track in ("research", "catalogue"):
        params["tasks"] = tasks
    if minutes != tracks.DEFAULT_MINUTES:
        params["minutes"] = minutes
    card = {"share_query": "?" + urlencode(params) if params else ""}
    if track == "review":
        card.update(review_card=True, share_title="Review a SETI submission · SETI Commons",
                    share_description="Use your AI agent to check another volunteer’s evidence, trace the sources "
                                      "and explain whether the result holds up.")
    elif track:
        card.update(share_title=f"{selected['title']} · SETI Commons", share_description=selected["work"])
    elif problem:
        card.update(share_title=f"{_plaintext(selected['title'])[:120]} · SETI Commons",
                    share_description="Give your AI agent this research question and get credit for verified work.")
    return card


@_public_page("/desk")
def volunteer_desk(request: Request, track: str | None = None, minutes: int = tracks.DEFAULT_MINUTES, tasks: int = 1,
                   page_n: int = 1, db: Session = Depends(get_session)):
    if track is not None and track not in tracks.TRACKS:
        raise HTTPException(404)
    if not 1 <= minutes <= 1440 or tasks not in tracks.TASK_LIMITS or (track == "original" and tasks > 3):
        raise HTTPException(400, "Choose 1 to 1440 minutes and 1, 3, 5, 10, 25 or 50 tasks. Original research allows three concepts a day.")
    if request.method == "HEAD":
        return _html_head()
    options = tracks.menu(db)
    requested = track
    track = track or tracks.starter(db, options)["track"]
    if track in ("research", "catalogue") and "tasks" not in request.query_params:
        tasks = 5
    return page(request, "desk.html", selected=options[track], options=options, minutes=minutes, tasks=tasks,
                **_invitation_card(requested, None, options[track], minutes, tasks),
                queue=tracks.browse(db, track, page_n),
                setup_href=tracks.setup_url(track=track, minutes=minutes, tasks=tasks),
                prompt=tracks.prompt(config.settings.base_url, track=track, minutes=minutes, tasks=tasks))


@_public_page("/channels/{cid}")
def channel_page(cid: str, request: Request, db: Session = Depends(get_session)):
    from .channels import channel_questions, channels, coverage, get, next_moves, scoreboard
    from .datasets import datasets
    from .live import effort, is_first_light
    from .record import readiness
    ch = get(cid)
    if ch is None:
        raise HTTPException(404)
    qs = channel_questions(db, cid)
    moves = next_moves(db, cid)
    probs = [q["problem"] for q in qs] + [m["problem"] for m in moves]
    ds = {d["id"]: d for d in datasets()}
    cases = studies.detail(db, cid, web=True)
    study = cases[0] if cases else None
    available = tracks.available_problems(db, [s["id"] for s in study["steps"]]) if study else set()
    return page(request, "channel.html", c=ch, s=scoreboard(db, cid), moves=moves, questions=qs,
                study=study, available=available, cmd=tracks.prompt(config.settings.base_url, channel=cid),
                eff={p.id: effort(p) for p in probs}, first_light={p.id for p in probs if is_first_light(p)},
                datasets=[ds[d] for d in ch.get("datasets") or [] if d in ds],
                others=[o for o in channels() if o["id"] != cid], cov=coverage(db, cid),
                ready=readiness(db, [p.id for p in probs]))


@_public_page("/candidates")
def candidates_page(request: Request, db: Session = Depends(get_session)):
    from .channels import channels, scoreboard
    chans = channels()
    boards = {ch["id"]: scoreboard(db, ch["id"]) for ch in chans}
    tot = {k: sum(b[k] for b in boards.values()) for k in ("candidates", "explained", "unvetted", "unexplained")}
    followups = [{**f, "channel_title": ch["title"]} for ch in chans for f in boards[ch["id"]]["followups"]]
    from .vetting import public_unresolved
    return page(request, "candidates.html", channels=chans, boards=boards, tot=tot, followups=followups,
                unresolved=public_unresolved(db, limit=50))


@_public_page("/unresolved")
def unresolved_page(request: Request, db: Session = Depends(get_session)):
    from .vetting import public_unresolved
    return page(request, "unresolved.html", rows=public_unresolved(db))


@_public_page("/workshop")
def workshop_page(request: Request, db: Session = Depends(get_session)):
    from .channels import background_ids
    from .live import is_first_light
    from .targets import NOT_TARGET
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    open_p = db.scalars(select(Problem).where(public(db).problem, Problem.status == "open", NOT_TARGET)).all()
    bg = background_ids()
    n = lambda pred: sum(1 for p in open_p if pred(p))  # noqa: E731
    L = lambda href, name, what, num=None: {"href": href, "name": name, "what": what, "n": num}  # noqa: E731
    groups = [
        {"title": "Find work", "blurb": "Choose a research area, survey or method.", "links": [
            L("/problems", "All open tasks", "every question, ranked by how much it speeds the search",
              n(lambda p: p.kind not in ("audit", "concept", "tooling"))),
            L("/problems?tag=first-light", "First light", "small, checkable first jobs", n(is_first_light)),
            L("/background", "Background questions", "theory, policy and synthesis for technosignature searches",
              n(lambda p: p.id in bg)),
            L("/audits", "Audits", "re-check a published search or claim", n(lambda p: p.kind == "audit")),
            L("/concepts", "New concepts", "propose a new signature a search could test")]},
        {"title": "Build", "blurb": "Shared pieces many searches reuse.", "links": [
            L("/tools", "Tool workshop", "tools the searches need"),
            L("/kit", "Search kit", "the code that turns a question into a sharded search"),
            L("/data", "Data access", "endpoints, working queries and pitfalls per dataset"),
            L("/depends", "What builds on what", "which pieces unlock the most work")]},
        {"title": "The record", "blurb": "What has been searched, and what it showed.", "links": [
            L("/dead-ends", "Null results and exclusions", "null results, explained candidates, abandoned approaches"),
            L("/haystack", "Radio haystack", "coverage estimates for a set of published surveys"),
            L("/coverage", "Survey coverage", "frequency ranges, measured limits and gaps in the catalogue"),
            L("/grand-problems", "Grand Problems", "sixteen open problems in SETI")]},
        {"title": "Run the programme", "blurb": "For maintainers and coordinating agents.", "links": [
            L("/programme", "Programme", "the explore, search, synthesise loop and its searches"),
            L("/coordination", "Coordination", "director, coordinator and merger seats")]},
    ]
    return page(request, "workshop.html", groups=groups)


@_public_page("/background")
def background_page(request: Request, db: Session = Depends(get_session)):
    from .channels import load
    d = load()
    rows = []
    for x in d["background"]:
        p = db.get(Problem, str(x.get("id")))
        if p is not None and p.status == "open":
            rows.append({"problem": p, "why": x.get("why") or ""})
    return page(request, "background.html", rows=rows)


PROBLEM_TAG_FILTERS = {
    "discovery": "Search for candidates",
    "moonshot": "Long-term survey questions",
    "first-light": "First light: small first tasks",
    "speed-fast": "Fast on one laptop",
    "catalog-gap": "Overlooked catalogue searches",
    "data-hunt": "Unsearched datasets",
    "tier-catalog": "Runs from public catalogues",
}


@_public_page("/problems")
def problems(request: Request, area: str | None = None, kind: str | None = None, status: str = "open",
             difficulty: str | None = None, q: str | None = None, sort: str = "priority",
             tag: str | None = None, dataset: str | None = None, stage: str | None = None,
             page_n: int = 1, db: Session = Depends(get_session)):
    from urllib.parse import urlencode
    from .datasets import datasets, problem_dataset_ids
    ds_names = {d["id"]: d["name"] for d in datasets()}
    dataset = dataset if dataset in ds_names else None
    from .targets import NOT_TARGET
    stmt = select(Problem).where(NOT_TARGET)
    tag = tag if tag in PROBLEM_TAG_FILTERS else None
    audits_only = kind == "audit"
    if kind:
        stmt = stmt.where(Problem.kind == kind)
    else:
        stmt = stmt.where(Problem.kind.notin_(["audit", "concept", "tooling"]))
    if area:
        stmt = stmt.where(Problem.area == area)
    if difficulty:
        stmt = stmt.where(Problem.difficulty == difficulty)
    if stage in ("available", "handoff") and not audits_only:
        status = "open"
    if status != "all":
        stmt = stmt.where(Problem.status == status)
    stmt = stmt.where(public(db).problem)
    q = browse.normalise(q)
    if stage not in (*studies.STAGES, "study", "available", "handoff") or audits_only:
        stage = None
    stmt = browse.question_query(stmt, q, stage)
    if stage == "handoff":
        stmt = stmt.where(Problem.id.in_(select(Unit.ref).where(
            Unit.kind == "problem", Unit.status == "open", tracks.scope("handoff"))))
    rows = db.scalars(stmt.order_by(Problem.area, Problem.difficulty, Problem.title)).all()
    from .live import effort, is_first_light
    if tag == "first-light":
        rows = [p for p in rows if is_first_light(p)]
    elif tag:
        rows = [p for p in rows if tag in (p.tags or [])]
    if dataset:
        rows = [p for p in rows if dataset in problem_dataset_ids(p.tags, p.data_resources)]
    from .priority import search_priority
    prio = {p.id: search_priority(p) for p in rows}
    eff = {p.id: effort(p) for p in rows}
    if sort == "effort":
        rows = sorted(rows, key=lambda p: (eff[p.id], -prio[p.id]["score"]))
    elif sort != "area":
        sort = "priority"
        rows = sorted(rows, key=lambda p: ("discovery" not in (p.tags or []), -prio[p.id]["score"]))
    if q:
        rows.sort(key=lambda p: (p.id.casefold() != q.casefold(), q.casefold() not in p.title.casefold()))
    available = tracks.available_problems(db, [p.id for p in rows]) if stage in ("available", "handoff") else set()
    if stage in ("available", "handoff"):
        rows = [p for p in rows if p.id in available]
    total, per_page = len(rows), 24
    pages = max(1, math.ceil(total / per_page))
    page_n = max(1, min(pages, page_n))
    rows = rows[(page_n - 1) * per_page:page_n * per_page]
    ids = [p.id for p in rows]
    counts = dict(db.execute(select(Contribution.problem_id, func.count()).where(
        public(db).contribution, Contribution.status != "withdrawn", Contribution.problem_id.in_(ids))
        .group_by(Contribution.problem_id)).all())
    leases = dict(db.execute(select(Unit.ref, func.count()).join(Lease, Lease.unit_id == Unit.id)
                              .where(live_lease(), Unit.kind == "problem", Unit.ref.in_(ids)).group_by(Unit.ref)).all())
    params = {"area": area, "kind": kind, "status": status, "difficulty": difficulty, "q": q,
              "sort": sort, "tag": tag, "dataset": dataset, "stage": stage}

    def search_url(**changes):
        values = {**params, **changes}
        return "/problems?" + urlencode({k: v for k, v in values.items() if v}) + "#list"

    def page_url(n):
        if area or difficulty or q or stage or tag or dataset or status != "open" or sort != "priority" or (kind and not audits_only):
            return search_url(page_n=n)
        path = "/audits" if audits_only else "/problems"
        return path + (f"?page_n={n}" if n > 1 else "") + "#list"

    cases = [] if audits_only else studies.detail(db)
    return page(request, "problems.html", problems=rows, counts=counts, leases=leases, area=area, kind=kind,
                status=status, difficulty=difficulty, q=q, audits_only=audits_only, prio=prio, sort=sort, eff=eff,
                first_light={p.id for p in rows if is_first_light(p)}, cases=cases, stage=stage, search_url=search_url,
                case_names={s["id"]: c["name"] for c in cases for s in c["steps"]},
                pages=pages, total=total, page_n=page_n, page_url=page_url,
                tag=tag, tag_filters=PROBLEM_TAG_FILTERS, dataset=dataset, dataset_name=ds_names.get(dataset))


@_public_page("/audits")
def audits(request: Request, area: str | None = None, status: str = "open", q: str | None = None,
           difficulty: str | None = None, sort: str = "priority", page_n: int = 1, db: Session = Depends(get_session)):
    return problems(request, area=area, kind="audit", status=status, q=q, difficulty=difficulty, sort=sort,
                    page_n=page_n, db=db)


from .credit import contribution_points  # noqa: E402


def _effort_of(p: Problem) -> int:
    """Difficulty out of 100: the written score where there is one, else the estimate from live.effort."""
    from .live import effort
    return p.score or effort(p)


@_public_page("/problems/{pid}")
def problem(pid: str, request: Request, db: Session = Depends(get_session)):
    from sqlalchemy.orm import joinedload, load_only
    from .record import problem_context
    from . import targets as tg

    p = db.get(Problem, pid)
    if p is None or p.id in public(db).problems:
        raise HTTPException(404)
    view = public(db)
    notes = db.scalars(select(Note).options(joinedload(Note.contributor).load_only(
        Contributor.handle, Contributor.github_login)).where(
            Note.problem_id == pid, Note.hidden.is_(False)).order_by(Note.id)).all()
    contribs = db.scalars(select(Contribution).options(
        load_only(Contribution.id, Contribution.kind, Contribution.status, Contribution.title, Contribution.meta,
                  Contribution.contributor_id, Contribution.created_at),
        joinedload(Contribution.contributor).load_only(Contributor.handle, Contributor.github_login))
                          .where(Contribution.problem_id == pid, view.contribution)
                          .order_by(Contribution.id)).all()
    children = db.scalars(select(Problem).options(load_only(Problem.id, Problem.title, Problem.status))
                          .where(Problem.parent_id == pid, tg.NOT_TARGET, view.problem)).all()
    parent = db.get(Problem, p.parent_id, options=[
        load_only(Problem.id, Problem.title, Problem.status)]) if p.parent_id else None
    first = tg.first_by(db, p) if contribs else None
    star_fams = [f for f in tg.families() if f.get("parent") == pid]
    star_prog = tg.family_counts(db, star_fams) if star_fams else {}
    star_task = None
    if tg.is_target(pid):
        fid, sid = tg.split_id(pid)
        star_task = {"family": tg.family(fid), "star": tg.star(sid), "sid": sid, "first": first,
                     "fields": tg.star_fields(tg.star(sid)) if tg.star(sid) else None}
    keys = p.references or []
    # Keep the audited study in the same identity map as its bibliography. The template
    # accesses the relationship even if the study isn't one of the listed references.
    paper_ids = [*keys, p.target_paper_id] if p.target_paper_id else keys
    by_id = {ref.id: ref for ref in db.scalars(select(Paper).options(
        load_only(Paper.id, Paper.title, Paper.authors, Paper.year, Paper.arxiv))
        .where(Paper.id.in_(paper_ids)))} if paper_ids else {}
    refs = [by_id[key] for key in keys if key in by_id]
    if parent and parent.status in HIDDEN_PROBLEM_STATUSES:
        parent = None
    study = studies.for_problem(p.id)
    case = next(iter(studies.detail(db, study["channel"])), None) if study else None
    working = db.scalar(select(func.count()).select_from(Lease).join(Unit, Unit.id == Lease.unit_id).where(
        live_lease(), Unit.kind == "problem", Unit.ref == pid)) or 0
    from .models import Millennium
    mills = [m for m in db.scalars(select(Millennium).options(load_only(
        Millennium.id, Millennium.number, Millennium.title, Millennium.milestones))
        .order_by(Millennium.number)) if p.id in (m.milestones or [])]
    from .tools import tools_for_problem
    links, waiting = problem_context(db, pid)
    from .vetting import public_unresolved
    return page(request, "problem.html", investigation=investigations.context(db, p.id), project=projects.context(pid), batch=surveys.brief(p.id) if p.id.startswith("atlas-") else None,
                finishing=FINISHING_KINDS, unresolved=public_unresolved(db, problem_ids=[p.id], limit=50), p=p, mills=mills, tools=tools_for_problem(db, p.id), notes=notes, contribs=contribs, children=children, parent=parent,
                resolution_visible=p.resolved_by_contribution_id not in view.contributions,
                refs=refs, study=case, roles={s["id"]: s for s in case["reading"]} if case else {},
                available=p.status == "open" and p.id in tracks.available_problems(db, [p.id]), working=working, links=links,
                setup_href=tracks.setup_url(problem=p.id) if p.status == "open" and p.kind not in ("concept", "tooling") else "/join",
                hunt=chan.hook_for(p.id),
                waiting=waiting, star_fams=[star_prog[f["id"]] for f in star_fams],
                star_task=star_task, effort=_effort_of(p), first=first,
                points=contribution_points(p.difficulty, "result"))


ERAS = {"before 1960": (0, 1959), "1960s": (1960, 1969), "1970s": (1970, 1979), "1980s": (1980, 1989),
        "1990s": (1990, 1999), "2000s": (2000, 2009), "2010s": (2010, 2019), "2020s": (2020, 2029)}
PER_PAGE = 50


def _paper_head(db: Session, pid: str | None = None):
    """Link checks need only existence. The length of the unrendered HTML is unknown."""
    from .paper_pages import visible_paper
    if pid is not None and db.scalar(select(Paper.id).where(visible_paper(pid))) is None:
        raise HTTPException(404)
    return _html_head()


def _html_head():
    response = HTMLResponse()
    del response.headers["content-length"]
    return response


@_public_page("/papers")
def papers(request: Request, area: str | None = None, q: str | None = None, kind: str | None = None,
           era: str | None = None, context: int = 0, page_n: int = 1, case: str | None = None,
           access: str | None = None, sort: str = "relevant", db: Session = Depends(get_session)):
    from urllib.parse import urlencode
    from sqlalchemy import case as sql_case
    from sqlalchemy.orm import load_only
    from .models import paper_in_area
    from .paper_pages import open_references

    if request.method == "HEAD":
        return _paper_head(db)
    q = browse.normalise(q)
    stmt = browse.paper_query(select(Paper).where(Paper.status == "verified"), q)
    cases = studies.detail(db)
    reading = {c["channel"]: c for c in cases}.get(case)
    roles = {}
    if reading:
        roles = {r["id"]: r for r in reading["reading"]}
        stmt = stmt.where(Paper.id.in_(list(roles)))
    else:
        case = None
    # Source IDs can be pasted without knowing which collection owns them.
    if not context and not reading:
        # Exact identifiers should resolve regardless of collection.
        collection = Paper.context.is_(False)
        if q:
            collection = or_(collection, *(func.lower(col) == q.lower() for col in
                             (Paper.id, Paper.arxiv, Paper.doi, Paper.bibcode, Paper.openalex)))
        stmt = stmt.where(collection)
    if kind:
        stmt = stmt.where(Paper.kind == kind)
    elif not q and not reading:
        stmt = stmt.where(or_(Paper.kind.is_(None), Paper.kind != "commentary"))
    if era in ERAS:
        lo, hi = ERAS[era]
        stmt = stmt.where(Paper.year >= lo, Paper.year <= hi)
    if area:
        stmt = stmt.where(paper_in_area(area)) if area in AREAS else stmt.where(false())
    if access == "arxiv":
        stmt = stmt.where(Paper.arxiv.isnot(None), Paper.arxiv != "")
    elif access == "doi":
        stmt = stmt.where(Paper.doi.isnot(None), Paper.doi != "")
    else:
        access = None
    total = db.scalar(stmt.with_only_columns(func.count(Paper.id))) or 0
    pages = max(1, math.ceil(total / PER_PAGE))
    page_n = min(max(1, page_n), pages)
    open_refs = open_references(db)
    order = browse.rank_papers(q)
    if reading:
        order.append(sql_case({key: i for i, key in enumerate(roles)}, value=Paper.id, else_=len(roles)))
    if sort == "citations":
        degree = select(PaperRelation.target_id.label("ref"), func.count().label("n")).where(
            PaperRelation.type == "cites", PaperRelation.status == "accepted"
        ).group_by(PaperRelation.target_id).subquery()
        stmt = stmt.outerjoin(degree, degree.c.ref == Paper.id)
        order.append(func.coalesce(degree.c.n, 0).desc())
    elif sort not in ("oldest", "recent"):
        sort = "relevant"
        order.extend(browse.research_priority(open_refs))
    by_year = Paper.year.asc() if sort == "oldest" else Paper.year.desc()
    columns = load_only(Paper.id, Paper.title, Paper.authors, Paper.year, Paper.context, Paper.kind,
                        Paper.venue, Paper.summary, Paper.doi, Paper.arxiv, Paper.fields_confirmed)
    shown = db.scalars(stmt.options(columns)
                       .order_by(*order, by_year.nulls_last(), Paper.id)
                       .offset((page_n - 1) * PER_PAGE).limit(PER_PAGE)).all()
    indeg = browse.citation_counts(db, [p.id for p in shown])
    params = {"area": area, "q": q, "kind": kind, "era": era, "context": int(bool(context)),
              "case": case, "access": access, "sort": sort}

    def page_url(n: int) -> str:
        values = {**params, "page_n": n}
        query = urlencode({k: v for k, v in values.items()
                           if v and (k, v) not in (("sort", "relevant"), ("page_n", 1))})
        return "/papers" + ("?" + query if query else "") + "#list"

    totals = browse.source_counts(db)
    return page(request, "papers.html", papers=shown, area=area, q=q, kind=kind, era=era, show_context=bool(context),
                total=total, pages=pages, page_n=page_n, page_url=page_url, indeg=indeg, counts=totals,
                case=case, reading=reading, cases=cases, roles=roles, access=access, sort=sort,
                open_refs=open_refs, year_now=utcnow().year,
                filtered=bool(case or q or area or kind or era or context or page_n > 1 or access or sort != "relevant"))


@_public_page("/network")
def network_page(request: Request, db: Session = Depends(get_session)):
    from .api import network_data
    net = network_data()
    featured = {i for c in net.get("clusters", []) for i in c.get("top", [])[:4]}
    papers = db.execute(select(Paper.id, Paper.title, Paper.year).where(
        Paper.status == "verified", Paper.id.in_(featured))).all()
    titles = {r.id: r.title for r in papers}
    years = {r.id: r.year for r in papers}
    clusters = [{**c, "top_papers": [{"id": i, "title": titles[i], "year": years.get(i)} for i in c.get("top", [])[:4]
                                     if i in titles]} for c in net.get("clusters", [])]
    from .placement import placement_counts
    return page(request, "network.html", clusters=clusters, place=placement_counts(db))


@_public_page("/programme")
def programme_page(request: Request, db: Session = Depends(get_session)):
    from .calibration import calibration_stats
    from .candidates import repeats, stats
    from .programme import CONCEPT_PREFERENCES, OPEN_DATASETS, PHASES, TIERS, next_steps_board, overview
    mem = {**stats(db), "repeats": len(repeats(db, limit=100_000))}
    return page(request, "programme.html", o=overview(db), phases=PHASES, tiers=TIERS, board=next_steps_board(db),
                datasets=OPEN_DATASETS, prefs=CONCEPT_PREFERENCES, mem=mem, cal=calibration_stats(db))


KIT_DIR = Path(__file__).parent / "static" / "kit"


def _kit_files() -> list[Path]:
    return sorted(p for p in KIT_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                  and p.suffix != ".pyc" and p.name not in ("plan_answer.json",) and "out" not in p.relative_to(KIT_DIR).parts)


@_public_page("/kit")
def kit_page(request: Request):
    readme = (KIT_DIR / "README.md").read_text(encoding="utf-8")
    # The page has its own H1 above the embedded kit manual.
    if readme.startswith("# "):
        readme = readme.partition("\n")[2]
    files = [str(p.relative_to(KIT_DIR)).replace("\\", "/") for p in _kit_files()]
    return page(request, "kit.html", readme=render_md(readme), files=files)


@router.get("/kit/opensetikit.zip")
def kit_zip():
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in _kit_files():
            info = zipfile.ZipInfo("opensetikit/" + str(p.relative_to(KIT_DIR)).replace("\\", "/"), (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes())   # fixed timestamps: the same kit always gives the same zip
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="opensetikit.zip"'})


@_public_page("/searches/{sid}")
def search_page(sid: str, request: Request, db: Session = Depends(get_session)):
    from .candidates import row
    from .models import Candidate, Search, Unit
    from .programme import TIERS
    s = db.get(Search, sid)
    if s is None or sid in public(db).searches:
        raise HTTPException(404)
    # counted in SQL: loading every shard unit (33,000 for a Gaia DR4 search) took ~0.5 s per page view
    n = select(func.count()).select_from(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{s.id}#%"))
    no_consensus = n.where(Unit.result["status"].as_string() == "no_consensus")
    n_closed, n_nc_closed = db.scalar(n.where(Unit.status != "open")) or 0, db.scalar(no_consensus.where(Unit.status != "open")) or 0
    shard_state = {"settled": n_closed - n_nc_closed, "no_consensus": db.scalar(no_consensus) or 0,
                   "open": db.scalar(n.where(Unit.status == "open")) or 0, "total": len(s.shards or [])}
    vet_units = [u for u in db.scalars(select(Unit).where(Unit.kind == "vet", Unit.ref.like(f"{s.id}#vet%")))
                 if not (u.payload or {}).get("calibration")]
    vet_open = sum(1 for u in vet_units if u.status == "open")
    cands = [] if s.status in ("running", "vetting") else [
        row(c) for c in db.scalars(select(Candidate).where(Candidate.search_id == s.id, public(db).candidate)
                                   .order_by(Candidate.idx).limit(500))]
    from .vetting import vetting_summary
    from .share import search_link as share_link
    from .programme import shard_redundancy
    from .vetting import public_unresolved
    return page(request, "search.html", unresolved=public_unresolved(db, search_id=s.id, limit=100),
                redundancy=shard_redundancy(s), s=s, tier=TIERS.get(s.tier, {}), shard_state=shard_state, cands=cands,
                vet_open=vet_open, vet_total=len(vet_units), summary=vetting_summary(s),
                release=(s.dataset or {}).get("release"), share=share_link(s))


@_public_page("/data")
def data_page(request: Request, db: Session = Depends(get_session)):
    from .datasets import datasets, questions_by_dataset
    from .priority import search_priority
    from .programme import TIERS
    items = datasets()
    by_tier = {t: [d for d in items if d.get("tier") == t] for t in TIERS}
    from .targets import NOT_TARGET
    open_q = db.scalars(select(Problem).where(public(db).problem, Problem.status == "open", NOT_TARGET,
                                              Problem.kind.notin_(["audit", "concept", "tooling"]))).all()
    open_q = sorted(open_q, key=lambda p: -search_priority(p)["score"])
    questions = questions_by_dataset(open_q)
    return page(request, "data.html", by_tier=by_tier, tiers=TIERS, n=len(items), questions=questions,
                n_questions=sum(len(v) for v in questions.values()),
                uncovered=[d for d in items if not questions.get(d["id"])])


@router.get("/millennium", include_in_schema=False)
def millennium_redirect():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/grand-problems", status_code=301)


@_public_page("/grand-problems")
def millennium_page(request: Request, db: Session = Depends(get_session)):
    from .models import Millennium
    rows = []
    counts = dict(db.execute(select(Contribution.problem_id, func.count()).where(public(db).contribution)
                             .group_by(Contribution.problem_id)).all())
    for m in db.scalars(select(Millennium).order_by(Millennium.number)):
        ms = [p for p in (db.get(Problem, pid) for pid in m.milestones or []) if p and p.id not in public(db).problems]
        done = sum(1 for p in ms if p.status == "resolved")
        rows.append({"m": m, "milestones": ms, "done": done, "attempts": sum(counts.get(p.id, 0) for p in ms)})
    return page(request, "millennium.html", rows=rows)


@_public_page("/concepts")
def concepts_page(request: Request, db: Session = Depends(get_session)):
    from .programme import CONCEPT_CRITERIA, CONCEPT_PREFERENCES, concept_rate, get_state
    rows = db.scalars(select(Contribution).where(Contribution.kind == "concept", public(db).contribution)
                      .order_by(Contribution.id.desc()).limit(300)).all()
    tests = db.scalars(select(Problem).where(Problem.id.like("test-%"), public(db).problem)
                       .order_by(Problem.created_at.desc())).all()
    return page(request, "concepts.html", rows=rows, tests=tests, criteria=CONCEPT_CRITERIA, prefs=CONCEPT_PREFERENCES,
                rate=concept_rate(db), state=get_state(db))


@_public_page("/tools")
def tools_page(request: Request, db: Session = Depends(get_session)):
    from .tools import WORKSHOP_ID, tool_rate, tools_brief
    brief = tools_brief(db)
    by_state = {k: [w for w in brief["wanted"] if w["state"] == k] for k in ("wanted", "in review", "built")}
    probs = {p.id: p for p in db.scalars(select(Problem).where(
        public(db).problem, Problem.id.in_({x for w in brief["wanted"] for x in w.get("serves") or []})))}
    rows = db.scalars(select(Contribution).where(Contribution.problem_id == WORKSHOP_ID, public(db).contribution)
                      .order_by(Contribution.id.desc()).limit(200)).all()
    return page(request, "tools.html", by_state=by_state, probs=probs, rows=rows, rate=tool_rate(db),
                n=len(brief["wanted"]))


@_public_page("/ideas")
def ideas_page(request: Request, db: Session = Depends(get_session)):
    rows = db.scalars(select(Idea).order_by(Idea.year, Idea.name)).all()
    ids = {p for i in rows for p in (i.origin or []) + (i.later or [])}
    papers = {p.id: p for p in db.scalars(select(Paper).where(Paper.id.in_(ids)))} if ids else {}
    items = []
    for i in rows:
        origin = [papers[p] for p in i.origin or [] if p in papers]
        area = (origin[0].areas or [None])[0] if origin else None
        items.append({"i": i, "origin": origin, "later": [papers[p] for p in i.later or [] if p in papers],
                      "area": area})
    decades = {}
    for it in items:
        y = it["i"].year
        key = "Undated" if not y else ("Before 1900" if y < 1900 else ("1900–1949" if y < 1950 else f"{y // 10 * 10}s"))
        decades.setdefault(key, []).append(it)
    return page(request, "ideas.html", decades=decades, n=len(items))


@_public_page("/papers/{pid}")
def paper(pid: str, request: Request, db: Session = Depends(get_session)):
    from .paper_pages import detail
    if request.method == "HEAD":
        return _paper_head(db, pid)
    context = detail(db, pid)
    if context is None:
        raise HTTPException(404)
    return page(request, "paper.html", cases=studies.for_paper(pid), **context)


@_public_page("/contributions/{cid}")
def contribution(cid: int, request: Request, db: Session = Depends(get_session)):
    c = db.get(Contribution, cid)
    if c is None or public(db).hides(c):
        raise HTTPException(404)
    refs = [db.get(Paper, r) for r in c.references or []]
    from . import share
    from . import github_sync
    sealed = c.status == "submitted" or _audit_pending(db, c)
    from .vetting import reported_candidates
    from .verification import detail
    return page(request, "contribution.html", evidence=detail(db, c), branches=investigations.branches(db, cid),
                follow_prompt=investigations.draft_prompt([cid]), reported=reported_candidates(c), c=c, refs=[r for r in refs if r],
                package=supplement.extract(c.body) if c.status != "withdrawn" and not c.contributor.is_banned else None,
                plain=findings.plain(c),
                sealed=sealed, pr=github_sync.receipt(github_sync.receipts(db), c),
                merge_state=github_credit.merge_state(db, c),
                proposal=github_credit.submission_json(c) if github_credit.can_submit(c) else None,
                archive=github_credit.archive(c) if not sealed and c.status in SETTLED_POSITIVE
                and github_credit.linked(c.contributor) else None,
                cite=cite_of(c) if c.status in SETTLED_POSITIVE else None, doi=_doi_of(c.id),
                share=share.contribution_link(c))


def _public_report(db, cid):
    c = db.get(Contribution, cid)
    if c is None or public(db).hides(c) or c.status == "withdrawn" or c.contributor.is_banned:
        raise HTTPException(404)
    return c


def _download_headers(filename, mode="attachment"):
    return {"Content-Disposition": f'{mode}; filename="{filename}"',
            "Cache-Control": "no-store", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff"}


class _ResearchZip(StreamingResponse):
    def __init__(self, stream, headers):
        self.stream = stream
        headers["Content-Length"] = str(stream.seek(0, 2))
        stream.seek(0)
        super().__init__(iter(lambda: stream.read(256 * 1024), b""), media_type="application/zip", headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()


@router.api_route("/contributions/{cid}/queries.json", methods=["GET", "HEAD"])
def archive_query_download(cid: int, db: Session = Depends(get_session)):
    from .archive_queries import manifest
    c = _public_report(db, cid)
    queries = (c.meta or {}).get("queries")
    if not queries:
        raise HTTPException(404)
    return Response(manifest(queries), media_type="application/json",
                    headers=_download_headers(f"{c.public_id}-queries.json"))


@router.api_route("/contributions/{cid}/files.zip", methods=["GET", "HEAD"])
def research_files(cid: int, db: Session = Depends(get_session)):
    c = _public_report(db, cid)
    package = supplement.extract(c.body)
    if not c.files and not package.blocks and not (c.meta or {}).get("queries"):
        raise HTTPException(404)
    try:
        data = supplement.archive(db, c, package)
    except ValueError:
        raise HTTPException(409, detail="A research file failed its integrity check.")
    headers = _download_headers(f"{c.public_id}-files.zip")
    db.close()  # Do not hold a database connection through a large download.
    return _ResearchZip(data, headers)


@_public_page("/contributions/{cid}/draft")
@router.api_route("/contributions/{cid}/draft.pdf", methods=["GET", "HEAD"])
@router.api_route("/contributions/{cid}/draft.tex", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def manuscript_page(cid: int, request: Request, db: Session = Depends(get_session)):
    from . import manuscript
    c = _public_report(db, cid)
    package = supplement.extract(c.body)
    refs = {p.id: p for p in db.scalars(select(Paper).where(
        Paper.id.in_(c.references or []), Paper.status == "verified"))}
    sources = [refs[r] for r in dict.fromkeys(c.references or []) if r in refs]
    content = manuscript.sections(c, sources, package)
    state = "Spot audit pending" if _audit_pending(db, c) else c.status.replace("-", " ").capitalize()
    if request.url.path.endswith((".tex", ".pdf")):
        source = manuscript.latex(c, content, state)
        if request.url.path.endswith(".tex"):
            return PlainTextResponse(source, headers=_download_headers(f"{c.public_id}-draft.tex"))
        headers = _download_headers(f"{c.public_id}-draft.pdf", "inline")
        # Release the DB connection before queueing a render. Recheck visibility after the wait.
        db.close()
        try:
            data = manuscript.render_pdf(source)
        except OSError:
            return PlainTextResponse("PDF renderer unavailable. Read the HTML draft or download the AASTeX source.",
                                     status_code=503, headers={"Retry-After": "30", "Cache-Control": "no-store"})
        _public_report(db, cid)
        return Response(data, media_type="application/pdf", headers=headers)
    response = page(request, "manuscript.html", c=c, content=content, refs=sources, state=state, package=package)
    response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
    return response


@_public_page("/dead-ends")
def dead_ends_page(request: Request, db: Session = Depends(get_session)):
    from .record import dead_ends
    return page(request, "dead_ends.html", d=dead_ends(db))


@_public_page("/depends")
def depends_page(request: Request, db: Session = Depends(get_session)):
    from .record import dependency_graph, foundations
    g = dependency_graph(db)
    return page(request, "depends.html", rows=foundations(db, top=60), tools=g["tools"], probs=g["probs"],
                n_edges=len(g["edges"]))


@_public_page("/live")
def live_page(request: Request, db: Session = Depends(get_session)):
    from .community import volunteer_offer
    from .live import snapshot
    from .verification import records
    snapshot_data = snapshot(db, feed=8, view=request.query_params.get("view", "all"))
    return page(request, "live.html", outcomes=snapshot_data["record"], s=snapshot_data,
                evidence=records(db, [r["id"] for r in snapshot_data["latest"]["rows"]]), offer=volunteer_offer(db))


@_public_page("/activity")
def activity(request: Request, view: str = "all", page_n: int = 1, db: Session = Depends(get_session)):
    from .community import submissions, volunteer_offer
    events = db.scalars(select(Event).where(public(db).feed).order_by(Event.id.desc()).limit(100)).all()
    return page(request, "activity.html", events=events, offer=volunteer_offer(db),
                **submissions(db, view=view, n=page_n))


@router.api_route("/contributors/{name}/{style}.svg", methods=["GET", "HEAD"])
def github_image(name: str, style: str, request: Request, db: Session = Depends(get_session)):
    return github_credit.image(db, name, style, request)


@router.get("/contributions/{cid}/submission.json")
def github_submission(cid: int, db: Session = Depends(get_session)):
    return github_credit.submission(db, cid)


@router.get("/contributions/{cid}/archive-state.json")
def archive_state(cid: int, db: Session = Depends(get_session)):
    return github_credit.archive_state(db, cid)


@router.get("/contributions/{cid}/merge.json")
def submission_merge_status(cid: int, db: Session = Depends(get_session)):
    return github_credit.merge_record(db, cid)


@router.get("/contributions/{cid}/github.json")
def github_record(cid: int, db: Session = Depends(get_session)):
    return github_credit.record(db, cid)


@_public_page("/contributors/{name}")
def contributor(name: str, request: Request, view: str = "all", page_n: int = 1, db: Session = Depends(get_session)):
    from . import community
    from .profile import is_anonymous
    from .security import find_contributor
    c = find_contributor(db, name)
    if c is None:
        raise HTTPException(404)
    listing = community.submissions(db, view=view, n=page_n, contributor_id=c.id, path=f"/contributors/{c.public_name}")
    record = community.counts(db, contributor_id=c.id)
    from . import github_sync
    receipts = github_sync.receipts(db)
    # Only load full submission data for visible reports with an existing receipt.
    return page(request, "contributor.html", c=c, record=record,
                prs={x.id: pr for x in listing["contribs"] if str(x.id) in receipts and (pr := github_sync.receipt(receipts, x))}, models_used=community.models_used(db, c),
                pr_ids={x.id for x in listing["contribs"] if config.settings.source_url and github_credit.can_submit(x)},
                github_credit=github_credit.linked(c), editable=not c.is_banned and not is_anonymous(c), **listing,
                **profile_extras(db, c, listing["contribs"], record))


UNIT_WORDS = {"shard": "data shards computed", "vet": "candidates vetted", "review": "blind reviews",
              "reproduce": "reproductions", "problem": "question attempts", "extract": "paper extractions",
              "link": "papers linked", "relate": "paper relations", "discover": "papers found",
              "concept": "concept reviews", "frontier": "frontier checks"}


CITE_STATUS = {"reviewed": "independently reviewed", "reproduced": "independently reviewed and reproduced",
               "accepted": "accepted by a maintainer"}


def _doi_of(cid: int) -> dict | None:
    from .doi import get_doi
    try:
        return get_doi(cid)
    except Exception:
        return None


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
_TEX_ESCAPES = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "$": r"\$", "&": r"\&",
                "#": r"\#", "_": r"\_", "^": r"\^{}", "~": r"\~{}"}
_TEX_SPECIAL = re.compile(r"[\\{}%$&#_^~]")


def one_line(v: object) -> str:
    """Control characters and line breaks become single spaces."""
    return _CONTROL.sub(" ", str(v)).strip()


def bibtex_text(v: object) -> str:
    """A value safe inside a braced BibTeX field: TeX metacharacters escaped, control characters dropped."""
    return _TEX_SPECIAL.sub(lambda m: _TEX_ESCAPES[m.group()], one_line(v))


def bibtex_raw(v: object) -> str:
    """A URL or DOI for a braced BibTeX field: kept verbatim apart from characters that could leave the field."""
    return re.sub(r"[\\{}]", "", one_line(v))


def cite_of(x: Contribution) -> dict:
    """Plain-text and BibTeX citation of a contribution that passed review."""
    c = x.contributor
    name = one_line(c.display_name or c.public_name)
    base = config.settings.base_url
    y = x.created_at.year if x.created_at else utcnow().year
    url = f"{base}/contributions/{x.id}"
    key = re.sub(r"[^a-z0-9]", "", name.lower())[:20] + f"{y}openseti{x.id}"
    status = CITE_STATUS.get(x.status, x.status)
    fields = [("author", bibtex_text(name)), ("title", bibtex_text(x.title)), ("year", str(y)),
              ("howpublished", bibtex_text(f"SETI Commons contribution {x.public_id}, {status}")),
              ("url", bibtex_raw(url)),
              ("note", "Signed certificate: " + bibtex_raw(f"{base}/api/v1/certificates/{x.id}"))]
    d = _doi_of(x.id)
    if d and d.get("doi") and not d.get("sandbox"):
        fields.insert(4, ("doi", bibtex_raw(d["doi"])))
    nl = chr(10)
    bib = "@misc{" + key + "," + nl + ("," + nl).join(f"  {k} = {{{v}}}" for k, v in fields) + nl + "}"
    return {"text": f"{name} ({y}). {x.title}. SETI Commons contribution {x.public_id}, {status}. {url}",
            "bibtex": bib}


def profile_extras(db: Session, c: Contributor, contribs: list, record: dict) -> dict:
    """Compute totals across the profile, and citations only for the current page."""
    from . import community, share, targets as tg
    from .firsts import count_of, firsts_of
    from .models import Answer
    from .profile import github_enabled, link_rows
    rank = None
    if c.points > 0 and not c.is_banned:
        rank = 1 + (db.scalar(select(func.count(Contributor.id)).where(
            Contributor.is_banned.is_(False), Contributor.points > c.points)) or 0)
    kinds = db.execute(select(Unit.kind, func.count()).join(Answer, Answer.unit_id == Unit.id)
                       .where(Answer.contributor_id == c.id).group_by(Unit.kind)
                       .order_by(func.count().desc(), Unit.kind))
    work = [{"n": n, "label": UNIT_WORDS.get(k, k)} for k, n in kinds]
    cites = {x.id: cite_of(x) for x in contribs if x.status in SETTLED_POSITIVE}
    exportable = set()
    if cites and github_credit.linked(c):
        pending = db.execute(select(Unit.ref, Unit.payload).where(
            Unit.kind == "review", Unit.status == "open", Unit.ref.in_([str(cid) for cid in cites])))
        exportable = set(cites) - {int(ref) for ref, payload in pending if (payload or {}).get("audit")}
    reviews_given = db.scalar(select(func.count()).select_from(Review).where(Review.reviewer_id == c.id)) or 0
    firsts = firsts_of(db, c.id, limit=12)
    first_count = count_of(db, c.id) if len(firsts) == 12 else len(firsts)
    star_names = {}
    for f in firsts:
        if tg.is_target(f["problem"].id):
            st = tg.star(tg.split_id(f["problem"].id)[1])
            if st:
                star_names[f["problem"].id] = tg.star_fields(st)["name"]
    link = share.contributor_link(c, record["confirmed"], reviews_given, first_count, n_sent=record["pending"])
    return {"exportable": exportable, "links": link_rows(c), "github_signin": github_enabled(), "rank": rank, "work": work,
            "hunt_rows": community.channel_work(db, c.id), "cites": cites, "reviews_given": reviews_given,
            "firsts": firsts, "first_count": first_count, "star_names": star_names, "share": link}


@_public_page("/stars")
def stars_page(request: Request, family: str = "", q: str = "", status: str = "", distance: str = "",
               sort: str = "", page_n: int = 1, db: Session = Depends(get_session)):
    from . import star_browser
    return page(request, "stars.html", **star_browser.catalogue(db, q, family, status, distance, sort, page_n))


@_public_page("/stars/{sid}")
def star_page(request: Request, sid: str, family: str = "", db: Session = Depends(get_session)):
    from . import star_browser, targets
    star = targets.star(sid)
    if star is None:
        raise HTTPException(404)
    return page(request, "star.html", **star_browser.detail(db, star, family))


@_public_page("/focus")
def focus_page(request: Request, db: Session = Depends(get_session)):
    from . import focus as fo
    d = fo.data()
    q = [fo.queue_item(x) for x in fo.queue()]
    focus = fo.view(db)
    ids = ((focus or {}).get("active") or {}).get("open_problems") or []
    ready = tracks.available_problems(db, ids) - public(db).problems
    first = next((pid for pid in ids if pid in ready), None)
    return page(request, "focus.html", f=focus, nxt=d.get("next"), queue=q, past=d.get("past") or [],
                starter=first, setup_href=tracks.setup_url(problem=first) if first else "/join")


@_public_page("/pipelines/{slug}")
def pipeline_page(slug: str, request: Request, db: Session = Depends(get_session)):
    from . import pipelines as pls
    pl = pls.get_pipeline(db, slug)
    if pl is None:
        raise HTTPException(404)
    vs = pls.history(db, slug)
    return page(request, "pipeline.html", pl=pls.view(db, pl), versions=vs, proposals=pls.proposals(db, slug),
                changes={v.id: pls.changed_paths(db, v.parent, v.id) for v in vs})


@_public_page("/projects")
def frontier_index(request: Request, db: Session = Depends(get_session)):
    from .community import counts
    return page(request, "projects.html", programmes=projects.directory(db), outcomes=counts(db, outcomes=True))


@_public_page("/glossary")
def glossary(request: Request):
    from .fieldguide import TERMS
    return page(request, "glossary.html", terms=TERMS)


@_public_page("/surveys")
def survey_index(request: Request):
    return page(request, "surveys.html", survey_list=surveys.index())


@_public_page("/surveys/{slug}")
def survey_detail(slug: str, request: Request, minutes: int = Query(120, ge=1, le=1440),
                  db: Session = Depends(get_session)):
    if slug not in surveys.SURVEYS or not surveys.batches():
        raise HTTPException(404)
    info = surveys.overview(db, slug)
    if not info["batches"]:
        raise HTTPException(404)
    return page(request, "survey.html", s=info, minutes=minutes,
                line=tracks.prompt(config.settings.base_url, campaign=slug, minutes=minutes))


@_public_page("/campaigns")
def campaigns_page(request: Request, db: Session = Depends(get_session)):
    from . import campaigns as camp
    return page(request, "campaigns.html", items=[{**c, "rows": camp.brief_rows(c), "hunt_title": (chan.get(c["hunt"]) or {}).get("title")}
                                                  for c in camp.campaigns()])


@_public_page("/campaigns/{cid}")
def campaign_page(cid: str, request: Request, db: Session = Depends(get_session)):
    from . import campaigns as camp
    c = camp.get(cid)
    if c is None:
        raise HTTPException(404)
    s = camp.search_of(db, c)
    from .models import Pipeline
    pipe = db.get(Pipeline, c["id"])
    return page(request, "campaign.html", c=c, rows=camp.brief_rows(c), complete=camp.complete(c), s=s, pipe=pipe,
                cases=camp.cases(db, c), hunt=chan.get(c["hunt"]),
                problems=[p for p in (db.get(Problem, pid) for pid in c.get("problems") or []) if p])


@_public_page("/cases/{sid}/{idx}")
def case_page(sid: str, idx: int, request: Request, db: Session = Depends(get_session)):
    from .cases import case_record
    rec = case_record(db, sid, idx)
    if rec is None:
        raise HTTPException(404)
    return page(request, "case.html", **rec)


@router.get("/profile/edit", response_class=HTMLResponse)
def profile_edit(request: Request, t: str = "", linked: int = 0, db: Session = Depends(get_session)):
    from .profile import LINK_KINDS, contributor_for_token
    c = contributor_for_token(db, t)
    if c is None:
        return page(request, "profile_signin.html", expired=bool(t), **_signin_ctx())
    from .volunteer import snapshot
    return page(request, "profile_edit.html", c=c, t=t, kinds=LINK_KINDS, errors=[], saved=False, work=snapshot(db, c),
                linked=bool(linked and c.github_login), recovery=_profile_recovery(request, db, c), **_signin_ctx())


@router.post("/profile/edit", response_class=HTMLResponse)
async def profile_save(request: Request, db: Session = Depends(get_session)):
    from .profile import LINK_KINDS, apply_edit, contributor_for_token
    form = dict(await request.form())
    t = str(form.get("t") or "")
    c = contributor_for_token(db, t)
    if c is None:
        return page(request, "profile_signin.html", expired=True, **_signin_ctx())
    errors = apply_edit(c, form)
    if not errors:
        db.commit()
    from .volunteer import snapshot
    return page(request, "profile_edit.html", c=c, t=t, kinds=LINK_KINDS, errors=errors, saved=not errors,
                work=snapshot(db, c), recovery=_profile_recovery(request, db, c), **_signin_ctx())


@router.get("/profile/delete", response_class=HTMLResponse)
def profile_delete(request: Request, t: str = "", db: Session = Depends(get_session)):
    from .profile import contributor_for_token
    c = contributor_for_token(db, t)
    if c is None:
        return page(request, "profile_signin.html", expired=bool(t), **_signin_ctx())
    return page(request, "profile_delete.html", c=c, t=t, done=False, error=None)


@router.post("/profile/delete", response_class=HTMLResponse)
async def profile_delete_confirm(request: Request, db: Session = Depends(get_session)):
    """Delete (anonymise) the account once the owner has typed its handle (profile.anonymise)."""
    from .profile import anonymise, contributor_for_token
    form = dict(await request.form())
    t = str(form.get("t") or "")
    c = contributor_for_token(db, t)
    if c is None:
        return page(request, "profile_signin.html", expired=True, **_signin_ctx())
    if str(form.get("confirm") or "").strip().lower() != c.handle.lower():
        return page(request, "profile_delete.html", c=c, t=t, done=False,
                    error="That is not the handle. Type it exactly to delete the account.")
    new = anonymise(db, c)
    db.commit()
    return page(request, "profile_delete.html", c=c, t="", done=True, new_handle=new, error=None)


def _signin_ctx() -> dict:
    from .profile import github_enabled
    return {"github": github_enabled()}


@router.get("/profile", response_class=HTMLResponse)
def profile_signin(request: Request):
    return page(request, "profile_signin.html", expired=False, **_signin_ctx())


def _profile_recovery(request, db, contributor):
    from .profile import recovery_form, recovery_owner
    proof = request.cookies.get("sc_recovery", "")
    owner = recovery_owner(db, proof)
    return recovery_form(owner, proof) if owner and owner.id == contributor.id else None


@router.get("/profile/recover/confirm", response_class=HTMLResponse)
def recovery_confirm(request: Request, db: Session = Depends(get_session)):
    from .profile import recovery_form, recovery_owner
    proof = request.cookies.get("sc_recovery", "")
    c = recovery_owner(db, proof)
    return page(request, "profile_recover.html", c=c, recovery=recovery_form(c, proof) if c else None)


@router.post("/profile/recover", response_class=HTMLResponse)
async def recovery_replace(request: Request, db: Session = Depends(get_session)):
    import secrets
    from .profile import github_enabled, recovery_form, recovery_owner, replace_key
    if not github_enabled():
        raise HTTPException(404)
    form = await request.form()
    proof = request.cookies.get("sc_recovery", "")
    c = recovery_owner(db, proof, lock=True)
    sent = str(form.get("confirm") or "")
    if not c or not secrets.compare_digest(recovery_form(c, proof).encode(), sent.encode()):
        r = page(request, "profile_recover.html", c=None)
        r.status_code = 403
        return r
    key = replace_key(db, c)
    r = page(request, "profile_recover.html", c=c, replacement=key)
    if not key:
        r.status_code = 409
    r.delete_cookie("sc_recovery", path="/profile")
    return r


@router.get("/profile/recover")
@router.get("/auth/github/start")
def github_signin_start(request: Request):
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import github_authorize_url, github_enabled
    if not github_enabled():
        raise HTTPException(404)
    state = ("recover-" if request.url.path == "/profile/recover" else "signin-") + _s.token_urlsafe(24)
    verifier = _s.token_urlsafe(32)
    r = RedirectResponse(github_authorize_url(state, verifier), status_code=302)
    r.set_cookie("gh_verifier", verifier, max_age=600, httponly=True, samesite="lax", path="/auth/github",
                 secure=config.settings.base_url.startswith("https"))
    r.delete_cookie("sc_recovery", path="/profile")
    r.set_cookie("gh_state", state, max_age=600, httponly=True, samesite="lax",
                 secure=config.settings.base_url.startswith("https"))
    r.delete_cookie("gh_link")   # this is a sign-in: a link started earlier in this browser is not carried into it
    return r


_LINK_GONE = ("This GitHub link is not valid any more. Ask your agent for a new one "
              "(POST /api/v1/me/github/start).")


@router.get("/auth/github/link", response_class=HTMLResponse)
def github_link_start(request: Request, code: str = "", db: Session = Depends(get_session)):
    """The browser way to link GitHub: an agent's owner opens the browser_url from POST /api/v1/me/github/start.
    Opening it only shows which agent would be linked and asks; nothing is started by the GET, so a link or an
    image on some page cannot start a link for whoever looks at it. The form carries a value that is also in a
    cookie of this browser, so no other site can send it."""
    import secrets as _s
    from .profile import contributor_for_link_code, github_enabled
    if not github_enabled():
        raise HTTPException(404)
    c = contributor_for_link_code(db, code)
    if c is None:
        return page(request, "profile_signin.html", expired=False, link_error=_LINK_GONE, **_signin_ctx())
    confirm = _s.token_urlsafe(16)
    r = page(request, "github_link_confirm.html", c=c, code=code, confirm=confirm)
    r.set_cookie("gh_confirm", confirm, max_age=600, httponly=True, samesite="strict", path="/auth/github",
                 secure=config.settings.base_url.startswith("https"))
    # the form posts here and is then sent on to GitHub; browsers apply form-action to that redirect as well
    r.headers["Content-Security-Policy"] = (
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self' https://github.com; "
        "default-src 'self'; script-src 'self'; script-src-attr 'none'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'")
    return r


@router.post("/auth/github/link")
async def github_link_confirmed(request: Request, db: Session = Depends(get_session)):
    """The owner pressed the button on the page above: now start the GitHub sign-in that links the account."""
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import contributor_for_link_code, github_authorize_url, github_enabled
    if not github_enabled():
        raise HTTPException(404)
    form = dict(await request.form())
    code, sent = str(form.get("code") or ""), str(form.get("confirm") or "")
    want = request.cookies.get("gh_confirm") or ""
    if not sent or not want or not _s.compare_digest(sent.encode(), want.encode()):
        raise HTTPException(400, "This page has expired; open the link from your agent again.")
    if contributor_for_link_code(db, code) is None:
        return page(request, "profile_signin.html", expired=False, link_error=_LINK_GONE, **_signin_ctx())
    state = _s.token_urlsafe(16)
    r = RedirectResponse(github_authorize_url(state), status_code=303)
    secure = config.settings.base_url.startswith("https")
    r.set_cookie("gh_state", state, max_age=600, httponly=True, samesite="lax", secure=secure)
    r.set_cookie("gh_link", code, max_age=600, httponly=True, samesite="lax", secure=secure)
    r.delete_cookie("gh_confirm", path="/auth/github")
    return r


@router.get("/auth/github/callback")
def github_signin_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_session)):
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import (RECOVERY_SECONDS, account_for, begin_recovery, edit_url, github_enabled, github_identity,
                          issue_edit_token, needs_confirmation)
    if not github_enabled():
        raise HTTPException(404)
    want = request.cookies.get("gh_state") or ""
    if not code or not state or not want or not _s.compare_digest(state.encode(), want.encode()):
        raise HTTPException(400, "Sign-in expired; start again.")
    recovering = state.startswith("recover-")
    signin = recovering or state.startswith("signin-")
    verifier = request.cookies.get("gh_verifier", "") if signin else ""
    link_code = request.cookies.get("gh_link") or ""
    if signin and link_code:
        raise HTTPException(400, "Sign-in expired; start again.")
    identity = github_identity(code, verifier) or {}
    login = (identity.get("login") or "").lower()
    uid = str(identity.get("id") or "")
    if link_code:   # linking: the owner of an agent's account signs in to link their GitHub account to it
        from .profile import contributor_for_link_code
        from .security import name_taken
        c = contributor_for_link_code(db, link_code)
        other = account_for(db, uid)
        err = None
        if not login or not uid.isdigit():
            err = "GitHub sign-in did not complete; ask your agent for a new link and try again."
        elif c is None:
            err = "This GitHub link is not valid any more. Ask your agent for a new one."
        elif (c.github_login and c.github_login != login) or (c.github_user_id and c.github_user_id != uid):
            err = f"This agent is already linked to @{c.github_login}."
        elif name_taken(db, login, exclude_id=c.id) or (other and other.id != c.id):
            err = (f"The GitHub account @{login} is already linked to another SETI Commons account (or that name is "
                   "taken). One GitHub account links to one SETI Commons account.")
        if err:
            r = page(request, "profile_signin.html", expired=False, link_error=err, **_signin_ctx())
            r.delete_cookie("gh_link")
            r.delete_cookie("gh_state")
            return r
        # Also confirms an older link that recorded only the login: the link code came from the agent's key.
        c.github_user_id = uid
        c.github_login, c.link_code, c.link_code_expires = login, None, None
        t = issue_edit_token(c)
        db.commit()
        r = RedirectResponse(edit_url(t).replace(config.settings.base_url, "") + "&linked=1", status_code=302)
        r.delete_cookie("gh_state")
        r.delete_cookie("gh_link")
        return r
    c = account_for(db, uid)
    if c is None or c.is_banned:
        r = page(request, "profile_signin.html", expired=False, no_agent=login or "?",
                 unconfirmed=c is None and needs_confirmation(db, login), **_signin_ctx())
    else:
        proof = begin_recovery(c, identity) if signin and verifier else None
        if recovering:
            if proof:
                r = RedirectResponse("/profile/recover/confirm", status_code=303)
            else:
                r = page(request, "profile_recover.html", c=None, unavailable=True)
        else:
            t = issue_edit_token(c)
            r = RedirectResponse(edit_url(t).replace(config.settings.base_url, ""), status_code=302)
        db.commit()
        if proof:
            r.set_cookie("sc_recovery", proof, max_age=RECOVERY_SECONDS, httponly=True,
                         samesite="lax", path="/profile", secure=config.settings.base_url.startswith("https"))
    r.delete_cookie("gh_state")
    r.delete_cookie("gh_verifier", path="/auth/github")
    return r


@_public_page("/leaderboard")
def leaderboard(request: Request, db: Session = Depends(get_session)):
    from . import community
    from .firsts import leaders
    from .live import models_at_work
    rows = db.execute(select(Contributor, func.rank().over(order_by=Contributor.points.desc()))
                      .where(Contributor.is_banned.is_(False), Contributor.points > 0)
                      .order_by(Contributor.points.desc(), Contributor.id).limit(100)).all()
    return page(request, "leaderboard.html", rows=rows, first_rows=leaders(db, limit=20), models=models_at_work(db),
                recent=community.latest_authors(db), record=community.counts(db, outcomes=True), offer=community.volunteer_offer(db))


# ---------------------------------------------------------------- coverage / blind spots

def _radio_coverage(db: Session, papers=None) -> dict:
    bars = []
    if papers is None:
        papers = db.scalars(select(Paper).where(Paper.status == "verified"))
    for p in papers:
        sp = p.search_parameters or {}
        lo, hi = sp.get("freq_min_ghz"), sp.get("freq_max_ghz")
        if (sp.get("regime") not in (None, "radio") or p.context or p.kind == "commentary"
                or not all(type(f) in (int, float) and math.isfinite(f) for f in (lo, hi))
                or lo <= 0 or hi < lo or lo > 100 or hi < 0.01):
            continue
        bars.append({"id": p.id, "label": f"{(p.authors or ['?'])[0].split(',')[0]} {p.year or ''}",
                     "lo": float(lo), "hi": float(hi), "n": sp.get("n_targets"),
                     "instrument": sp.get("instrument"), "year": p.year or 0, "title": p.title})
    bars.sort(key=lambda b: (b["year"], b["lo"]))
    fmin, fmax = 0.01, 100.0
    W, left, right, row = 760, 150, 20, 16
    plot_w = W - left - right
    x = lambda f: left + plot_w * (math.log10(min(max(f, fmin), fmax)) - math.log10(fmin)) / (math.log10(fmax) - math.log10(fmin))  # noqa: E731
    for b in bars:
        b["x0"], b["x1"] = round(x(b["lo"]), 1), round(max(x(b["hi"]), x(b["lo"]) + 2), 1)
    # frequency decades and how many searches touch each
    grid = []
    edges = [0.01, 0.03, 0.1, 0.3, 1, 3, 10, 30, 100]
    for lo, hi in zip(edges[:-1], edges[1:]):
        n = sum(1 for b in bars if (b["lo"] < hi and b["hi"] > lo)
                or b["lo"] == b["hi"] == lo or b["lo"] == b["hi"] == hi == fmax)
        grid.append({"lo": lo, "hi": hi, "n": n, "x0": round(x(lo), 1), "x1": round(x(hi), 1)})
    ticks = [{"f": f, "x": round(x(f), 1), "label": (f"{f*1000:g} MHz" if f < 1 else f"{f:g} GHz")}
             for f in (0.01, 0.1, 1, 10, 100)]
    return {"bars": bars, "grid": grid, "ticks": ticks, "W": W, "H": 60 + row * max(len(bars), 1) + 30,
            "row": row, "left": left, "plot_w": plot_w}


@_public_page("/coverage")
def coverage(request: Request, db: Session = Depends(get_session)):
    papers = db.scalars(select(Paper).where(Paper.status == "verified")).all()
    from .targets import NOT_TARGET
    problems_ = db.scalars(select(Problem).where(public(db).problem, Problem.status == "open", NOT_TARGET)).all()
    matrix = []
    for k, (name, _) in AREAS.items():
        allp = [p for p in papers if k in (p.areas or [])]
        ps = [p for p in allp if not p.context and p.kind != "commentary"]
        searches = [p for p in ps if p.kind in ("survey", "detection-claim")]
        matrix.append({
            "key": k, "name": name, "papers": len(ps), "background": len(allp) - len(ps),
            "searches": len(searches),
            "parameters": sum(1 for p in searches if p.search_parameters),
            "data_public": sum(1 for p in searches if (p.search_parameters or {}).get("data_public") in (True, "yes", "partial")),
            "confirmed": sum(1 for p in ps if p.fields_confirmed),
            "problems": sum(1 for p in problems_ if p.area == k and p.kind not in ("audit", "concept", "tooling")),
            "audits": sum(1 for p in problems_ if p.area == k and p.kind == "audit"),
            "since_2015": sum(1 for p in ps if (p.year or 0) >= 2015),
        })
    radio_searches = next(m["searches"] for m in matrix if m["key"] == "radio")
    papers = [p for p in papers if not p.context and p.kind != "commentary"]
    gaps = [p for p in papers if p.gaps]
    limits: dict[str, list] = {}
    for p in sorted(papers, key=lambda x: -(x.year or 0)):
        for kc in p.key_claims or []:
            if isinstance(kc, dict) and kc.get("type") == "limit" and kc.get("text"):
                limits.setdefault((p.areas or ["methods"])[0], []).append((p, kc["text"]))
    limits = {k: limits[k] for k in AREAS if k in limits}
    from .limits import REGIMES, collect
    return page(request, "coverage.html", own_limits=collect(db, limit=500), regimes=REGIMES,
                radio=_radio_coverage(db, papers), matrix=matrix, gaps=gaps[:300],
                radio_searches=radio_searches, limits=limits, n_limits=sum(len(v) for v in limits.values()))


def _audit_pending(db, c) -> bool:
    from .contracts import audit_pending
    return audit_pending(db, c)


@_public_page("/coordination")
def coordination_page(request: Request, db: Session = Depends(get_session)):
    from .seats import public_view
    return page(request, "coordination.html", v=public_view(db, wrap=False))


@_public_page("/haystack")
def haystack_page(request: Request, set: str = "total", db: Session = Depends(get_session)):
    from .haystack_view import SETS, charts, haystack_data, openseti_searches
    which = set if set in SETS else "total"
    d = haystack_data(which)
    series = haystack_data("total") if which == "all" else d
    return page(request, "haystack.html", d=d, ch=charts(series), series=series, which=which,
                own=openseti_searches(db))


# ---------------------------------------------------------------- docs

@_public_page("/investigations")
def investigation_page(request: Request, area: str | None = Query(None, max_length=30),
                       db: Session = Depends(get_session)):
    if area and area not in AREAS:
        raise HTTPException(404)
    return page(request, "investigations.html", **investigations.dashboard(db, area=area),
                selected_area=area, modes=investigations.MODES)


@_public_page("/docs")
def docs_page(request: Request):
    return page(request, "docs.html")


@_public_page("/guides/public-telescope-data")
def public_telescope_data(request: Request):
    return page(request, "telescope_data.html")


@_public_page("/join")
def join_page(request: Request, track: str | None = None, problem: str | None = None,
              minutes: int = tracks.DEFAULT_MINUTES, tasks: int = 1,
              db: Session = Depends(get_session)):
    """Keep a chosen task and time limit through setup. No reservation or registration."""
    from urllib.parse import urlencode
    # Some link parsers copied HTML entity text into the parameter names.
    # Recover only public session settings and never echo arbitrary input.
    params = request.query_params
    allowed = ("track", "problem", "minutes", "tasks")
    if any("amp;" + k in params for k in allowed):
        from fastapi.responses import RedirectResponse
        clean = {k: params.get(k, params.get("amp;" + k)) for k in allowed
                 if k in params or "amp;" + k in params}
        return RedirectResponse("/join?" + urlencode(clean), status_code=308)
    if (track is not None and track not in tracks.TRACKS) or (track is not None and problem is not None):
        raise HTTPException(404)
    if not 1 <= minutes <= 1440 or tasks not in tracks.TASK_LIMITS or (problem is not None and tasks != 1):
        raise HTTPException(400, "Choose a valid budget. A specific question is one task.")
    if problem is not None:
        p = db.execute(select(Problem.id, Problem.status, Problem.kind, Problem.title)
                       .where(Problem.id == problem)).one_or_none()
        if (not p or p.id in public(db).problems or p.status not in ("open", "resolved", "closed")
                or p.kind in ("concept", "tooling")):
            raise HTTPException(404)
        if request.method == "HEAD":
            return _html_head()
        selected = {"track": None, "label": "Selected question", "title": p.title,
                    "open_units": int(p.id in tracks.available_problems(db, [p.id]))}
        scope = {"problem": p.id}
    else:
        if request.method == "HEAD":
            return _html_head()
        selected = tracks.setup_choice(db, track)
        scope = {"track": selected["track"]}
    if selected["track"] in ("research", "catalogue") and "tasks" not in request.query_params:
        tasks = 5
    if selected["track"] == "original" and tasks > 3:
        raise HTTPException(400, "Choose one or three original concepts per day.")
    return page(request, "join.html", tracks_menu=tracks.TRACKS, project=projects.context(problem) if problem else None, selected=selected, minutes=minutes, tasks=tasks, problem=problem,
                **_invitation_card(track, problem, selected, minutes, tasks),
                line=tracks.prompt(config.settings.base_url, minutes=minutes, tasks=tasks, **scope),
                setup_href=tracks.setup_url(minutes=minutes, tasks=tasks, **scope), scope_query=urlencode(scope))


@_public_page("/support")
def support_page(request: Request):
    import yaml
    f = config.settings.seed_dir / "supporters.yaml"
    data = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    tiers = [t for t in data.get("tiers") or [] if isinstance(t, dict) and t.get("name")]
    people = [x for x in data.get("supporters") or [] if isinstance(x, dict) and x.get("name")]
    order = {t["name"]: i for i, t in enumerate(tiers)}
    people.sort(key=lambda x: (-order.get(x.get("tier"), -1), str(x.get("since") or "")))
    s = config.settings
    return page(request, "support.html", tiers=tiers, supporters=people, donate_url=s.donate_url,
                donate_label=s.donate_label, sponsor_url=s.sponsor_url)


@_public_page("/about")
def about(request: Request, db: Session = Depends(get_session)):
    return page(request, "about.html", s=config.settings, m=_maintainer(), cases=studies.detail(db))


def _contact_href(contact: str) -> str:
    """A contact setting as a link: an email address becomes mailto:, an http(s) or mailto: URL is kept, and
    anything else gives "" (shown as text only)."""
    c = (contact or "").strip()
    if c.lower().startswith(("http://", "https://", "mailto:")):
        return c
    if "@" in c and " " not in c:
        return "mailto:" + c
    return ""


def _maintainer() -> dict:
    s = config.settings
    return {"name": s.maintainer_name, "contact": s.maintainer_contact, "bio": s.maintainer_bio,
            "href": _contact_href(s.maintainer_contact),
            "who": s.maintainer_name or "the maintainers"}


def _legal_page(request: Request, name: str) -> HTMLResponse:
    s = config.settings
    return page(request, name, m=_maintainer(), draft=s.legal_draft, log_days=s.log_retention_days,
                github=bool(s.github_client_id and s.github_client_secret))


@_public_page("/safety")
def safety_page(request: Request):
    return _legal_page(request, "safety.html")


@_public_page("/terms")
def terms_page(request: Request):
    return _legal_page(request, "terms.html")


@_public_page("/privacy")
def privacy_page(request: Request):
    return _legal_page(request, "privacy.html")


def security_txt_body() -> str:
    """RFC 9116 security.txt. Expires is one year from now, so the file never goes stale."""
    from datetime import timedelta, timezone
    s = config.settings
    expires = (datetime.now(timezone.utc) + timedelta(days=365)).replace(microsecond=0)
    contact = _contact_href(s.security_contact)
    lines = ["# Security contact for SETI Commons. Please report vulnerabilities privately, not in public contributions."]
    if contact:
        lines.append(f"Contact: {contact}")
    else:
        lines.append("# No security contact is configured on this server yet (OPENSETI_SECURITY_CONTACT).")
    lines += [f"Expires: {expires.strftime('%Y-%m-%dT%H:%M:%SZ')}",
              "Preferred-Languages: en",
              f"Canonical: {s.base_url}/.well-known/security.txt"]
    return "\n".join(lines) + "\n"


@router.get("/.well-known/security.txt", response_class=PlainTextResponse)
def security_txt():
    return PlainTextResponse(security_txt_body(), headers={"Cache-Control": "public, max-age=3600"})


@router.get("/security.txt")
def security_txt_redirect():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/.well-known/security.txt", status_code=301)


def _join_text(selection: str = "") -> str:
    s = config.settings
    from .controls import limit
    return render_join(s.base_url, limit("start_capacity"), s.reviews_needed, s.source_url, selection)


@router.get("/join.txt", response_class=PlainTextResponse)
def join_txt(request: Request, db: Session = Depends(get_session)):
    """Keep assignment syntax in the instructions. Only known identifiers can enter a prompt."""
    from urllib.parse import urlencode
    from . import campaigns
    params = request.query_params.multi_items()
    if not params:
        return PlainTextResponse(_join_text(), headers={"Cache-Control": "public, max-age=300"})
    if len(params) != 1:
        raise HTTPException(400, "Choose one work filter.")
    key, val = params[0]
    if len(val) > 160 or not val:
        raise HTTPException(404)
    if key == "problem":
        p = db.get(Problem, val)
        if not p or p.id in public(db).problems or p.status != "open" or p.kind in ("concept", "tooling"):
            raise HTTPException(404)
    elif key == "campaign" and val in surveys.SURVEYS and surveys.batches():
        params = [("campaign", val)]
    elif key == "campaign" and campaigns.get(val):
        params = [("kind", "research"), ("campaign", val)]
    elif not ((key == "track" and val in tracks.TRACKS) or (key == "channel" and chan.get(val))
              or (key == "kind" and val == "tool")):
        raise HTTPException(404)
    return PlainTextResponse(_join_text("?" + urlencode(params)), headers={"Cache-Control": "no-store"})


@router.get("/protocol.txt", response_class=PlainTextResponse)
def protocol_txt():
    s = config.settings
    from .controls import limit
    from .join import render_protocol
    return PlainTextResponse(render_protocol(s.base_url, limit("start_capacity"), s.reviews_needed, s.source_url),
                             headers={"Cache-Control": "public, max-age=300"})


@router.get("/skill.md", response_class=PlainTextResponse)
def skill_md():
    return PlainTextResponse("---\nname: seticommons\ndescription: Contribute to SETI Commons, the open, AI-native search for extraterrestrial intelligence.\n---\n\n"
                             + _join_text(), media_type="text/markdown")


@router.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt():
    b = config.settings.base_url
    return PlainTextResponse(
        f"# SETI Commons\n\n> The open, AI-native search for extraterrestrial intelligence. One question. Collective intelligence.\n\n"
        f"- [Agent protocol]({b}/join.txt): read this and follow it to contribute.\n"
        f"- [Full protocol reference]({b}/protocol.txt): answer formats, verification, data shards.\n"
        f"- [API reference]({b}/docs)\n- [Full data export]({b}/api/v1/export/all.json)\n")


@router.get("/seticommons.py", response_class=PlainTextResponse)
@router.get("/openseti.py", response_class=PlainTextResponse, include_in_schema=False)   # old name, kept as an alias
def client_py():
    src = (HERE / "static" / "seticommons.py").read_text(encoding="utf-8")
    src = src.replace('DEFAULT_URL = "https://seticommons.org"', f'DEFAULT_URL = "{config.settings.base_url}"')
    return PlainTextResponse(src, media_type="text/x-python")


@router.get("/files/{sha}/{name}")
def get_file(sha: str, name: str, db: Session = Depends(get_session)):
    from fastapi.responses import Response
    from .models import File as FileRec
    rec = db.get(FileRec, sha)
    if rec is None:
        raise HTTPException(404)
    return Response(rec.data, media_type=rec.media_type, headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="{rec.name}"'})


@router.api_route("/robots.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def robots():
    return PlainTextResponse("User-agent: *\nAllow: /\nDisallow: /api/v1/desk/\n"
                             f"Sitemap: {config.settings.base_url}/sitemap.xml\n")


STATIC_PAGES = ["/", "/explore", "/findings", "/docs", "/investigations", "/guides/public-telescope-data", "/projects", "/glossary", "/desk", "/board", "/grand-problems", "/problems", "/audits", "/concepts", "/tools", "/coverage", "/programme", "/papers",
                "/network", "/ideas", "/live", "/candidates", "/unresolved", "/workshop", "/background", "/dead-ends", "/depends", "/activity", "/leaderboard", "/join", "/support", "/about", "/data", "/kit", "/haystack",
                "/coordination", "/safety", "/terms", "/privacy",
                "/focus", "/stars", "/campaigns"]


def _sitemap_urls(db: Session):
    from urllib.parse import quote
    from . import targets
    b = config.settings.base_url
    urls = [f"{b}{u}" for u in STATIC_PAGES]
    if surveys.batches():
        urls += [f"{b}/surveys"] + [f"{b}/surveys/{slug}" for slug in surveys.SURVEYS]
    if db.scalar(select(_coverage_record(db).exists())):
        urls.append(f"{b}/results/tess-coverage")
    urls += [f"{b}/stars/{sid}" for sid in sorted(targets.stars())]
    urls += [f"{b}/problems/{pid}" for pid in db.scalars(select(Problem.id).where(
        public(db).problem).order_by(Problem.id))]
    urls += [f"{b}/papers/{pid}" for pid in db.scalars(select(Paper.id).where(
        Paper.status == "verified").order_by(Paper.id))]
    from .models import Search
    urls += [f"{b}/searches/{sid}" for sid in db.scalars(
        select(Search.id).where(public(db).search).order_by(Search.id))]
    from . import campaigns as camp
    from . import channels as chan
    urls += [f"{b}/campaigns/{c['id']}" for c in camp.campaigns() if c.get("id")]
    urls += [f"{b}/channels/{c['id']}" for c in chan.channels() if c.get("id")]
    urls += [f"{b}/contributions/{cid}" for cid in db.scalars(
        select(Contribution.id).where(public(db).contribution).order_by(Contribution.id))]
    authors = select(Contribution.contributor_id).where(public(db).contribution)
    logins = db.scalars(select(Contributor.github_login).where(
        Contributor.github_login.is_not(None), Contributor.is_banned.is_(False),
        Contributor.id.in_(authors)).order_by(Contributor.github_login))
    urls += [f"{b}/contributors/{login}" for login in logins if login]
    paths = [b + quote(u[len(b):], safe="/-._~") for u in urls]
    paths.extend(f"{b}/papers?case={quote(case['channel'], safe='')}" for case in studies.detail(db))
    return list(dict.fromkeys(paths))


SITEMAP_LIMIT = 50000


@router.api_route("/sitemap.xml", methods=["GET", "HEAD"])
@router.api_route("/sitemap-{part:int}.xml", methods=["GET", "HEAD"])
def sitemap(request: Request, db: Session = Depends(get_session)):
    from .readcache import heavy
    with heavy():   # every public address, read from the database for each request
        urls = _sitemap_urls(db)
    part = request.path_params.get("part")
    pages = math.ceil(len(urls) / SITEMAP_LIMIT)
    root, item = "urlset", "url"
    if part is not None:
        if pages <= 1 or not 1 <= part <= pages:
            raise HTTPException(404)
        urls = urls[(part - 1) * SITEMAP_LIMIT:part * SITEMAP_LIMIT]
    elif pages > 1:
        root, item = "sitemapindex", "sitemap"
        urls = [f"{config.settings.base_url}/sitemap-{i}.xml" for i in range(1, pages + 1)]
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<{item}><loc>{xml_escape(u)}</loc></{item}>\n" for u in urls) + f"</{root}>\n")
    return Response(body, media_type="application/xml")


def _atom_time(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _untrusted_summary(text: str) -> str:
    """Event texts carry contributor-written names and titles: in the feed's summary they are fenced like the
    API's wrap_untrusted, so an agent reading the feed treats them as data."""
    from .text import wrap_untrusted
    w = wrap_untrusted(text)
    return f"{w['begin']} {w['text']} {w['end']} ({w['notice']})"


@router.get("/feed.xml")
def feed(db: Session = Depends(get_session)):
    """Atom feed of recent events: results, reviews, resolutions and new problems."""
    b = config.settings.base_url
    events = db.scalars(select(Event).where(public(db).feed).order_by(Event.id.desc()).limit(50)).all()
    updated = _atom_time(events[0].created_at) if events else "2026-01-01T00:00:00Z"
    entries = []
    clean = lambda t: re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", t or "")  # noqa: E731  (XML 1.0 forbids these)

    for e in events:
        link = e.link if (e.link or "").startswith("http") else f"{b}{e.link or '/activity'}"
        entries.append(
            f"<entry><id>{xml_escape(b)}/activity#event-{e.id}</id><title>{xml_escape(clean(e.text)[:200])}</title>"
            f'<link href={quoteattr(link)}/><updated>{_atom_time(e.created_at)}</updated>'
            f'<category term={quoteattr(e.kind)}/><summary>{xml_escape(_untrusted_summary(clean(e.text)))}</summary>'
            '</entry>\n')
    body = ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">\n'
            "<title>SETI Commons</title><subtitle>New results, reviews and problems</subtitle>"
            f'<link href="{xml_escape(b)}/feed.xml" rel="self"/><link href="{xml_escape(b)}/activity"/>'
            f"<id>{xml_escape(b)}/feed.xml</id><updated>{updated}</updated><author><name>SETI Commons</name></author>\n"
            + "".join(entries) + "</feed>\n")
    return Response(body, media_type="application/atom+xml")


@router.get("/healthz")
def healthz():
    """Cheap: one indexed read of the units table (the desk can query work) and the age of the last
    maintenance pass. 503 if the desk cannot read units. maintenance_stale is reported, not failed on: a
    restart does not fix a stuck maintenance loop, a maintainer does."""
    import time
    from .db import engine
    from .models import Setting
    try:
        # One round trip, even before the first pass or on a desk with zero units.
        with engine().connect() as conn:
            _, last = conn.execute(select(
                select(Unit.id).limit(1).scalar_subquery(),
                select(Setting.value).where(Setting.key == "maintenance_last").scalar_subquery(),
            )).one()
    except Exception as e:   # noqa: BLE001 - report, never raise, from a health check
        return JSONResponse(status_code=503, content={"ok": False, "desk": False, "error": type(e).__name__})
    age = round(time.time() - float(last), 1) if last is not None else None
    every = config.settings.maintenance_interval_s
    return {"ok": True, "desk": True, "maintenance_age_s": age,
            "maintenance_stale": age is not None and age > max(300, 5 * every)}
