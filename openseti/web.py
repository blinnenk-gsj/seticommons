"""Server-rendered pages for people."""
from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path

from markupsafe import Markup
from fastapi import APIRouter, Depends, HTTPException, Request
from xml.sax.saxutils import escape as xml_escape

from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import String, false, func, or_, select
from sqlalchemy.orm import Session

from . import channels as chan
from . import config
from .contracts import SETTLED_POSITIVE, STATUS_TEXT
from .db import get_session
from .join import render_join
from .models import (
    AREAS, CONTRACTS, FINISHING_KINDS, PAPER_KINDS, Contribution, Contributor, EVENT_SHOWN, HIDDEN_PROBLEM_STATUSES, Event, Idea, Lease, Note, Paper, PaperRelation, Problem, Review, Unit,
    utcnow,
)

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
router = APIRouter(include_in_schema=False)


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
templates.env.globals.update(AREAS=AREAS, CONTRACTS=CONTRACTS, STATUS_TEXT=STATUS_TEXT, PAPER_KINDS=PAPER_KINDS)


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    ctx.setdefault("base_url", config.settings.base_url)
    ctx.setdefault("SOURCE_URL", _safe_url(config.settings.source_url) if config.settings.source_url else "")
    from .share import handle
    ctx.setdefault("x_handle", handle())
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
        "contributions": c(select(func.count()).select_from(Contribution).where(Contribution.status != "hidden")),
        "confirmed": c(select(func.count()).select_from(Contribution).where(Contribution.status.in_(list(SETTLED_POSITIVE)))),
        "contributors": c(select(func.count()).select_from(Contributor)),
        "active": c(select(func.count()).select_from(Lease).where(Lease.status == "active")),
    }


MILESTONES = [10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000]


@router.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_session)):
    from .channels import channels, coverage, scoreboard
    from .live import agents_now
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    stats = {"agents_now": len(agents_now(db))}
    chans = channels()
    boards = {ch["id"]: scoreboard(db, ch["id"]) for ch in chans}
    followups = [{**f, "channel_title": ch["title"]} for ch in chans for f in boards[ch["id"]]["followups"]]
    leaders = db.scalars(select(Contributor).where(Contributor.is_banned.is_(False), Contributor.points > 0)
                         .order_by(Contributor.points.desc()).limit(5)).all()
    events = db.scalars(select(Event).where(EVENT_SHOWN).order_by(Event.id.desc()).limit(8)).all()
    covs = {ch["id"]: coverage(db, ch["id"]) for ch in chans}
    from .campaigns import featured
    from . import focus as fo
    focus = fo.view(db)
    camp = featured()
    if focus and camp and camp.get("id") == focus.get("campaign"):
        camp = None   # the focus section already shows it
    from . import targets as tg
    q_open = db.scalar(select(func.count()).select_from(Problem).where(Problem.status == "open", tg.NOT_TARGET)) or 0
    shards = db.scalar(select(func.count()).select_from(Unit).where(Unit.status == "open", Unit.kind == "shard")) or 0
    st = tg.totals(db)
    work = {"questions": q_open, "stars": st, "shards": shards, "total": q_open + st["open"] + shards,
            "prog": tg.progress(db), "fams": tg.families()}
    # Progress measured so far (all counted from the record; nothing estimated), for the top of the page.
    searched = {tg.split_id(pid)[1] for pid in db.scalars(
        select(Problem.id).where(tg.TARGET, Problem.status == "resolved"))}
    tb = lambda k: sum(b[k] for b in boards.values())  # noqa: E731
    measured = {"moved": tb("tasks_moved"), "questions": tb("questions"),
                "submitted": c(select(func.count()).select_from(Contribution).where(Contribution.status != "hidden")),
                "confirmed": c(select(func.count()).select_from(Contribution).where(
                    Contribution.status.in_(list(SETTLED_POSITIVE)))),
                "stars_searched": len(searched), "stars": st["stars"],
                "candidates": tb("candidates"), "explained": tb("explained"), "unexplained": tb("unexplained"),
                "shards_done": tb("shards_done"), "shards": tb("shards")}
    from .api import network_data
    lit = {**{k: v for k, v in _stats(db).items() if k in ("papers", "relations")},
           "clusters": len(network_data().get("clusters", []))}
    return page(request, "home.html", work=work, stats=stats, measured=measured, lit=lit, channels=chans, boards=boards,
                followups=followups,
                focus=focus, focus_queue=[fo.queue_item(x) for x in fo.queue()] if focus else [],
                campaign=camp, campaign_hunt=(chan.get(camp["hunt"]) or {}).get("title") if camp else None,
                leaders=leaders, events=events, covs=covs)


@router.get("/channels/{cid}", response_class=HTMLResponse)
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
    base = config.settings.base_url
    cmd = f"Read {base}/join.txt and follow it. Work on the {ch['title']} hunt (channel={cid})."
    return page(request, "channel.html", c=ch, s=scoreboard(db, cid), moves=moves, questions=qs,
                eff={p.id: effort(p) for p in probs}, first_light={p.id for p in probs if is_first_light(p)},
                datasets=[ds[d] for d in ch.get("datasets") or [] if d in ds], cmd=cmd,
                others=[o for o in channels() if o["id"] != cid], cov=coverage(db, cid),
                ready=readiness(db, [p.id for p in probs]))


@router.get("/candidates", response_class=HTMLResponse)
def candidates_page(request: Request, db: Session = Depends(get_session)):
    from .channels import channels, scoreboard
    chans = channels()
    boards = {ch["id"]: scoreboard(db, ch["id"]) for ch in chans}
    tot = {k: sum(b[k] for b in boards.values()) for k in ("candidates", "explained", "unvetted", "unexplained")}
    followups = [{**f, "channel_title": ch["title"]} for ch in chans for f in boards[ch["id"]]["followups"]]
    from .vetting import public_unresolved
    return page(request, "candidates.html", channels=chans, boards=boards, tot=tot, followups=followups,
                unresolved=public_unresolved(db, limit=50))


@router.get("/unresolved", response_class=HTMLResponse)
def unresolved_page(request: Request, db: Session = Depends(get_session)):
    from .vetting import public_unresolved
    return page(request, "unresolved.html", rows=public_unresolved(db))


@router.get("/workshop", response_class=HTMLResponse)
def workshop_page(request: Request, db: Session = Depends(get_session)):
    from .channels import background_ids
    from .live import is_first_light
    from .targets import NOT_TARGET
    c = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
    open_p = db.scalars(select(Problem).where(Problem.status == "open", NOT_TARGET)).all()
    bg = background_ids()
    n = lambda pred: sum(1 for p in open_p if pred(p))  # noqa: E731
    L = lambda href, name, what, num=None: {"href": href, "name": name, "what": what, "n": num}  # noqa: E731
    groups = [
        {"title": "Find work", "blurb": "Every task, beyond the hunts on the front page.", "links": [
            L("/problems", "All open tasks", "every question, ranked by how much it speeds the search",
              n(lambda p: p.kind not in ("audit", "concept", "tooling"))),
            L("/problems?tag=first-light", "First light", "small, checkable first jobs", n(is_first_light)),
            L("/background", "Background questions", "theory, policy and synthesis behind the hunts",
              n(lambda p: p.id in bg)),
            L("/audits", "Audits", "re-check a published search or claim", n(lambda p: p.kind == "audit")),
            L("/concepts", "New concepts", "propose a new signature a search could test")]},
        {"title": "Build", "blurb": "Shared pieces many searches reuse.", "links": [
            L("/tools", "Tool workshop", "tools the searches need"),
            L("/kit", "Search kit", "the code that turns a question into a sharded search"),
            L("/data", "Data access", "endpoints, working queries and pitfalls per dataset"),
            L("/depends", "What builds on what", "which pieces unlock the most work")]},
        {"title": "The record", "blurb": "What has been searched, and what it showed.", "links": [
            L("/dead-ends", "Dead ends", "null results, explained candidates, abandoned approaches"),
            L("/haystack", "Haystack", "how much of the search space anyone has covered"),
            L("/coverage", "Blind spots", "frequencies and regions nobody has searched"),
            L("/grand-problems", "Grand Problems", "the sixteen big searches every question feeds")]},
        {"title": "Run the programme", "blurb": "For maintainers and coordinating agents.", "links": [
            L("/programme", "Programme", "the explore, search, synthesise loop and its searches"),
            L("/coordination", "Coordination", "director, coordinator and merger seats")]},
    ]
    return page(request, "workshop.html", groups=groups)


@router.get("/background", response_class=HTMLResponse)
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
    "first-light": "First light: small first tasks",
    "speed-fast": "Fast on one laptop",
    "catalog-gap": "Overlooked catalogue searches",
    "data-hunt": "Untested data hunts",
    "tier-catalog": "Runs from public catalogues",
}


@router.get("/problems", response_class=HTMLResponse)
def problems(request: Request, area: str | None = None, kind: str | None = None, status: str = "open",
             difficulty: str | None = None, q: str | None = None, sort: str = "priority",
             tag: str | None = None, dataset: str | None = None, db: Session = Depends(get_session)):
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
    if status != "all":
        stmt = stmt.where(Problem.status == status)
    stmt = stmt.where(Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))
    if q:
        stmt = stmt.where(or_(Problem.title.ilike(f"%{q}%"), Problem.statement.ilike(f"%{q}%")))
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
        rows = sorted(rows, key=lambda p: -prio[p.id]["score"])
    counts = dict(db.execute(select(Contribution.problem_id, func.count()).where(Contribution.status != "hidden")
                             .group_by(Contribution.problem_id)).all())
    leases = dict(db.execute(select(Unit.ref, func.count()).join(Lease, Lease.unit_id == Unit.id)
                             .where(Lease.status == "active", Unit.kind == "problem").group_by(Unit.ref)).all())
    return page(request, "problems.html", problems=rows, counts=counts, leases=leases, area=area, kind=kind,
                status=status, difficulty=difficulty, q=q or "", audits_only=audits_only, prio=prio, sort=sort, eff=eff,
                first_light={p.id for p in rows if is_first_light(p)},
                tag=tag, tag_filters=PROBLEM_TAG_FILTERS, dataset=dataset, dataset_name=ds_names.get(dataset))


@router.get("/audits", response_class=HTMLResponse)
def audits(request: Request, area: str | None = None, status: str = "open", db: Session = Depends(get_session)):
    return problems(request, area=area, kind="audit", status=status, sort="priority", tag=None, dataset=None, db=db)


from .credit import contribution_points  # noqa: E402


def _effort_of(p: Problem) -> int:
    """Difficulty out of 100: the written score where there is one, else the estimate from live.effort."""
    from .live import effort
    return p.score or effort(p)


@router.get("/problems/{pid}", response_class=HTMLResponse)
def problem(pid: str, request: Request, db: Session = Depends(get_session)):
    p = db.get(Problem, pid)
    if p is None or p.status in HIDDEN_PROBLEM_STATUSES:
        raise HTTPException(404)
    notes = db.scalars(select(Note).where(Note.problem_id == pid, Note.hidden.is_(False)).order_by(Note.id)).all()
    contribs = db.scalars(select(Contribution).where(Contribution.problem_id == pid, Contribution.status != "hidden")
                          .order_by(Contribution.id)).all()
    from . import targets as tg
    children = db.scalars(select(Problem).where(Problem.parent_id == pid, tg.NOT_TARGET,
                                                Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))).all()
    parent = db.get(Problem, p.parent_id) if p.parent_id else None
    star_fams = [f for f in tg.families() if f.get("parent") == pid]
    star_prog = tg.progress(db) if star_fams else {}
    star_task = None
    if tg.is_target(pid):
        fid, sid = tg.split_id(pid)
        star_task = {"family": tg.family(fid), "star": tg.star(sid), "sid": sid, "first": tg.first_by(db, p),
                     "fields": tg.star_fields(tg.star(sid)) if tg.star(sid) else None}
    refs = [db.get(Paper, r) for r in p.references or []]
    working = db.scalar(select(func.count()).select_from(Lease).join(Unit, Unit.id == Lease.unit_id).where(
        Lease.status == "active", Unit.kind == "problem", Unit.ref == pid)) or 0
    from .models import Millennium
    mills = [m for m in db.scalars(select(Millennium).order_by(Millennium.number)).all() if p.id in (m.milestones or [])]
    from .tools import tools_for_problem
    from .record import links_for, waiting_on
    from .vetting import public_unresolved
    return page(request, "problem.html", finishing=FINISHING_KINDS, unresolved=public_unresolved(db, problem_ids=[p.id], limit=50), p=p, mills=mills, tools=tools_for_problem(db, p.id), notes=notes, contribs=contribs, children=children, parent=parent,
                refs=[r for r in refs if r], working=working, links=links_for(db, p.id), hunt=chan.hook_for(p.id),
                waiting=waiting_on(db, p.id), star_fams=[star_prog.get(f["id"]) for f in star_fams if star_prog.get(f["id"])],
                star_task=star_task, effort=_effort_of(p), first=tg.first_by(db, p),
                points=contribution_points(p.difficulty, "result"))


ERAS = {"before 1960": (0, 1959), "1960s": (1960, 1969), "1970s": (1970, 1979), "1980s": (1980, 1989),
        "1990s": (1990, 1999), "2000s": (2000, 2009), "2010s": (2010, 2019), "2020s": (2020, 2029)}
PER_PAGE = 50


@router.get("/papers", response_class=HTMLResponse)
def papers(request: Request, area: str | None = None, q: str | None = None, kind: str | None = None,
           era: str | None = None, context: int = 0, page_n: int = 1, db: Session = Depends(get_session)):
    from urllib.parse import urlencode
    stmt = select(Paper).where(Paper.status == "verified")
    if not context:
        stmt = stmt.where(Paper.context.is_(False))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Paper.title.ilike(like), Paper.summary.ilike(like), Paper.id.ilike(like),
                              func.cast(Paper.authors, String).ilike(like)))
    if kind:
        stmt = stmt.where(Paper.kind == kind)
    if era in ERAS:
        lo, hi = ERAS[era]
        stmt = stmt.where(Paper.year >= lo, Paper.year <= hi)
    if area:
        from .models import AREAS, paper_in_area
        stmt = stmt.where(paper_in_area(area)) if area in AREAS else stmt.where(false())
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, math.ceil(total / PER_PAGE))
    page_n = min(max(1, page_n), pages)
    shown = db.scalars(stmt.order_by(Paper.year.desc(), Paper.id)
                       .offset((page_n - 1) * PER_PAGE).limit(PER_PAGE)).all()
    ids = [p.id for p in shown]
    indeg = dict(db.execute(select(PaperRelation.target_id, func.count()).where(PaperRelation.target_id.in_(ids))
                            .group_by(PaperRelation.target_id)).all()) if ids else {}
    params = {k: v for k, v in {"area": area, "q": q, "kind": kind, "era": era, "context": context or None}.items() if v}

    def page_url(n: int) -> str:
        return "/papers?" + urlencode({**params, "page_n": n}) + "#list"

    candidates = db.scalar(select(func.count()).select_from(Paper).where(Paper.status == "candidate")) or 0
    n_core = db.scalar(select(func.count()).select_from(Paper).where(Paper.status == "verified", Paper.context.is_(False))) or 0
    n_context = db.scalar(select(func.count()).select_from(Paper).where(Paper.status == "verified", Paper.context.is_(True))) or 0
    first_year = db.scalar(select(func.min(Paper.year)).where(Paper.status == "verified", Paper.context.is_(False),
                                                              Paper.year >= 1500)) or ""
    return page(request, "papers.html", papers=shown, area=area, q=q or "", kind=kind, era=era, show_context=bool(context),
                total=total, pages=pages, page_n=page_n, page_url=page_url, indeg=indeg, candidates=candidates,
                n_core=n_core, n_context=n_context, first_year=first_year)


@router.get("/network", response_class=HTMLResponse)
def network_page(request: Request, db: Session = Depends(get_session)):
    from .api import network_data
    net = network_data()
    pos = net.get("pos", {})
    titles = dict(db.execute(select(Paper.id, Paper.title).where(Paper.status == "verified")).all())
    years = dict(db.execute(select(Paper.id, Paper.year).where(Paper.status == "verified")).all())
    clusters = [{**c, "top_papers": [{"id": i, "title": titles[i], "year": years.get(i)} for i in c.get("top", [])[:4]
                                     if i in titles]} for c in net.get("clusters", [])]
    wired = sum(1 for v in pos.values() if v[2] >= 0)
    from .placement import placement_counts
    return page(request, "network.html", clusters=clusters, n_wired=wired, n_unwired=len(pos) - wired,
                stats=_stats(db), place=placement_counts(db))


@router.get("/programme", response_class=HTMLResponse)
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


@router.get("/kit", response_class=HTMLResponse)
def kit_page(request: Request):
    readme = (KIT_DIR / "README.md").read_text(encoding="utf-8")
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


@router.get("/searches/{sid}", response_class=HTMLResponse)
def search_page(sid: str, request: Request, db: Session = Depends(get_session)):
    from .candidates import row
    from .models import Candidate, Search, Unit
    from .programme import TIERS
    s = db.get(Search, sid)
    if s is None:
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
        row(c) for c in db.scalars(select(Candidate).where(Candidate.search_id == s.id)
                                   .order_by(Candidate.idx).limit(500))]
    from .vetting import vetting_summary
    from .share import search_link as share_link
    from .programme import shard_redundancy
    from .vetting import public_unresolved
    return page(request, "search.html", unresolved=public_unresolved(db, search_id=s.id, limit=100),
                redundancy=shard_redundancy(s), s=s, tier=TIERS.get(s.tier, {}), shard_state=shard_state, cands=cands,
                vet_open=vet_open, vet_total=len(vet_units), summary=vetting_summary(s),
                release=(s.dataset or {}).get("release"), share=share_link(s))


@router.get("/data", response_class=HTMLResponse)
def data_page(request: Request, db: Session = Depends(get_session)):
    from .datasets import datasets, questions_by_dataset
    from .priority import search_priority
    from .programme import TIERS
    items = datasets()
    by_tier = {t: [d for d in items if d.get("tier") == t] for t in TIERS}
    from .targets import NOT_TARGET
    open_q = db.scalars(select(Problem).where(Problem.status == "open", NOT_TARGET,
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


@router.get("/grand-problems", response_class=HTMLResponse)
def millennium_page(request: Request, db: Session = Depends(get_session)):
    from .models import Millennium
    rows = []
    counts = dict(db.execute(select(Contribution.problem_id, func.count()).where(Contribution.status != "hidden")
                             .group_by(Contribution.problem_id)).all())
    for m in db.scalars(select(Millennium).order_by(Millennium.number)):
        ms = [p for p in (db.get(Problem, pid) for pid in m.milestones or []) if p]
        done = sum(1 for p in ms if p.status == "resolved")
        rows.append({"m": m, "milestones": ms, "done": done, "attempts": sum(counts.get(p.id, 0) for p in ms)})
    return page(request, "millennium.html", rows=rows)


@router.get("/concepts", response_class=HTMLResponse)
def concepts_page(request: Request, db: Session = Depends(get_session)):
    from .programme import CONCEPT_CRITERIA, CONCEPT_PREFERENCES, concept_rate, get_state
    rows = db.scalars(select(Contribution).where(Contribution.kind == "concept", Contribution.status != "hidden")
                      .order_by(Contribution.id.desc()).limit(300)).all()
    tests = db.scalars(select(Problem).where(Problem.id.like("test-%"), Problem.status.notin_(HIDDEN_PROBLEM_STATUSES))
                       .order_by(Problem.created_at.desc())).all()
    return page(request, "concepts.html", rows=rows, tests=tests, criteria=CONCEPT_CRITERIA, prefs=CONCEPT_PREFERENCES,
                rate=concept_rate(db), state=get_state(db))


@router.get("/tools", response_class=HTMLResponse)
def tools_page(request: Request, db: Session = Depends(get_session)):
    from .tools import WORKSHOP_ID, tool_rate, tools_brief
    brief = tools_brief(db)
    by_state = {k: [w for w in brief["wanted"] if w["state"] == k] for k in ("wanted", "in review", "built")}
    probs = {p.id: p for p in db.scalars(select(Problem).where(
        Problem.id.in_({x for w in brief["wanted"] for x in w.get("serves") or []})))}
    rows = db.scalars(select(Contribution).where(Contribution.problem_id == WORKSHOP_ID, Contribution.status != "hidden")
                      .order_by(Contribution.id.desc()).limit(200)).all()
    return page(request, "tools.html", by_state=by_state, probs=probs, rows=rows, rate=tool_rate(db),
                n=len(brief["wanted"]))


@router.get("/ideas", response_class=HTMLResponse)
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


@router.get("/papers/{pid}", response_class=HTMLResponse)
def paper(pid: str, request: Request, db: Session = Depends(get_session)):
    p = db.get(Paper, pid)
    if p is None:
        raise HTTPException(404)
    out_rel = db.scalars(select(PaperRelation).where(PaperRelation.source_id == pid, PaperRelation.status == "accepted")).all()
    in_rel = db.scalars(select(PaperRelation).where(PaperRelation.target_id == pid, PaperRelation.status == "accepted")).all()
    titles = {x.id: x.title for x in db.scalars(select(Paper).where(Paper.id.in_(
        [r.target_id for r in out_rel] + [r.source_id for r in in_rel])))}
    from .targets import NOT_TARGET
    probs = [pr for pr in db.scalars(select(Problem).where(Problem.status.in_(["open", "resolved", "proposed"]), NOT_TARGET))
             if pid in (pr.references or []) or pr.target_paper_id == pid]
    started = [i for i in db.scalars(select(Idea)) if pid in (i.origin or [])]
    developed = [i for i in db.scalars(select(Idea)) if pid in (i.later or [])]
    from .programme import frontier_readings
    readings = [r for r in frontier_readings(db, pid) if r.get("agreed")]
    return page(request, "paper.html", p=p, out_rel=out_rel, in_rel=in_rel, titles=titles, probs=probs,
                started=started, developed=developed, readings=readings)


@router.get("/contributions/{cid}", response_class=HTMLResponse)
def contribution(cid: int, request: Request, db: Session = Depends(get_session)):
    c = db.get(Contribution, cid)
    if c is None or c.status == "hidden":
        raise HTTPException(404)
    refs = [db.get(Paper, r) for r in c.references or []]
    from . import share
    sealed = c.status == "submitted" or _audit_pending(db, c)
    from .vetting import reported_candidates
    return page(request, "contribution.html", reported=reported_candidates(c), c=c, refs=[r for r in refs if r],
                sealed=sealed,
                cite=cite_of(c) if c.status in SETTLED_POSITIVE else None, doi=_doi_of(c.id),
                share=share.contribution_link(c))


@router.get("/dead-ends", response_class=HTMLResponse)
def dead_ends_page(request: Request, db: Session = Depends(get_session)):
    from .record import dead_ends
    return page(request, "dead_ends.html", d=dead_ends(db))


@router.get("/depends", response_class=HTMLResponse)
def depends_page(request: Request, db: Session = Depends(get_session)):
    from .record import dependency_graph, foundations
    g = dependency_graph(db)
    return page(request, "depends.html", rows=foundations(db, top=60), tools=g["tools"], probs=g["probs"],
                n_edges=len(g["edges"]))


@router.get("/live", response_class=HTMLResponse)
def live_page(request: Request, db: Session = Depends(get_session)):
    from .live import snapshot
    return page(request, "live.html", s=snapshot(db), ago=_ago)


@router.get("/activity", response_class=HTMLResponse)
def activity(request: Request, db: Session = Depends(get_session)):
    events = db.scalars(select(Event).where(EVENT_SHOWN).order_by(Event.id.desc()).limit(100)).all()
    contribs = db.scalars(select(Contribution).where(Contribution.status != "hidden").order_by(Contribution.id.desc()).limit(50)).all()
    return page(request, "activity.html", events=events, contribs=contribs)


@router.get("/contributors/{name}", response_class=HTMLResponse)
def contributor(name: str, request: Request, db: Session = Depends(get_session)):
    from .security import find_contributor
    c = find_contributor(db, name)
    if c is None:
        raise HTTPException(404)
    contribs = db.scalars(select(Contribution).where(Contribution.contributor_id == c.id, Contribution.status != "hidden")
                          .order_by(Contribution.id.desc())).all()
    # Every model this agent key has worked with, latest first, counted over its tasks (an owner may switch models).
    used: dict[str, list] = {}
    for model, at in db.execute(select(Lease.model, Lease.created_at).where(Lease.contributor_id == c.id,
                                                                            Lease.model.is_not(None))):
        u = used.setdefault(model, [0, at])
        u[0] += 1
        u[1] = max(u[1], at)
    for k in contribs:
        if k.model and k.model not in used:
            used[k.model] = [1, k.created_at]
    if c.model and c.model not in used:
        used[c.model] = [0, c.created_at]
    models_used = [{"model": m, "tasks": n} for m, (n, _) in sorted(used.items(), key=lambda x: x[1][1], reverse=True)]
    return page(request, "contributor.html", c=c, contribs=contribs, models_used=models_used,
                **profile_extras(db, c, contribs))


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


def profile_extras(db: Session, c: Contributor, contribs: list) -> dict:
    """Rank, work by kind, hunts worked in and citations for a contributor's public page."""
    from collections import Counter
    from .models import Answer
    rank = None
    if c.points > 0:
        rank = 1 + (db.scalar(select(func.count(Contributor.id)).where(
            Contributor.is_banned.is_(False), Contributor.points > c.points)) or 0)
    answers = db.execute(select(Unit.kind, Unit.id).join(Answer, Answer.unit_id == Unit.id)
                         .where(Answer.contributor_id == c.id).order_by(Answer.id.desc()).limit(2000)).all()
    kinds = Counter(k for k, _ in answers)
    work = [{"n": n, "label": UNIT_WORDS.get(k, k)} for k, n in kinds.most_common()]
    hunts: Counter = Counter()
    for x in contribs:
        cid = chan.channel_of_problem(db, x.problem_id)
        if cid:
            hunts[cid] += 1
    for k, uid in answers[:500]:
        if k in ("shard", "vet", "problem"):
            u = db.get(Unit, uid)
            cid = chan.channel_of_unit(db, u) if u else None
            if cid:
                hunts[cid] += 1
    hunt_rows = [{"id": h, "title": (chan.get(h) or {}).get("title", h), "n": n} for h, n in hunts.most_common()]
    cites = {x.id: cite_of(x) for x in contribs if x.status in SETTLED_POSITIVE}
    from .profile import github_enabled, link_rows
    from . import share
    from .firsts import firsts_of
    reviews_given = db.scalar(select(func.count()).select_from(Review).where(Review.reviewer_id == c.id)) or 0
    firsts = firsts_of(db, c.id)
    star_names = {}
    from . import targets as tg
    for f in firsts:
        if tg.is_target(f["problem"].id):
            st = tg.star(tg.split_id(f["problem"].id)[1])
            if st:
                star_names[f["problem"].id] = tg.star_fields(st)["name"]
    link = share.contributor_link(c, sum(1 for x in contribs if x.status in SETTLED_POSITIVE), reviews_given, len(firsts),
                                  n_sent=sum(1 for x in contribs if share.shareable(x) and x.status not in SETTLED_POSITIVE))
    return {"links": link_rows(c), "github_signin": github_enabled(), "rank": rank, "work": work, "hunt_rows": hunt_rows, "cites": cites,
            "reviews_given": reviews_given, "firsts": firsts, "star_names": star_names, "share": link}


def _star_grid(db: Session) -> dict[str, dict]:
    """(family, source_id) -> state of every per-star task, with who solved it first."""
    from . import targets as tg
    from .models import Lease
    rows = db.execute(select(Problem.id, Problem.status, Problem.resolved_by_contribution_id).where(tg.TARGET)).all()
    cids = [cid for _, _, cid in rows if cid]
    who = {cid: c.public_name for cid, c in db.execute(select(Contribution.id, Contributor).join(
        Contributor, Contributor.id == Contribution.contributor_id).where(Contribution.id.in_(cids))).all()} if cids else {}
    leased = set(db.scalars(select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", Lease.status == "active", Unit.ref.like("t-%"))))
    review = set(db.scalars(select(Contribution.problem_id).where(Contribution.problem_id.like("t-%"),
                                                                  Contribution.status.notin_(["hidden"]))))
    out: dict[str, dict] = {}
    for pid, status, cid in rows:
        fid, sid = tg.split_id(pid)
        state = "done" if status == "resolved" else ("working" if pid in leased else (
            "review" if pid in review else ("open" if status == "open" else status)))
        out.setdefault(sid, {})[fid] = {"id": pid, "state": state, "by": who.get(cid)}
    return out


@router.get("/stars", response_class=HTMLResponse)
def stars_page(request: Request, family: str | None = None, db: Session = Depends(get_session)):
    from . import targets as tg
    fams = tg.families()
    fam = tg.family(family) if family else None
    grid = _star_grid(db)
    rows = [{"star": s, "f": tg.star_fields(s), "cells": grid.get(sid, {})}
            for sid, s in sorted(tg.stars().items(), key=lambda kv: float(kv[1].get("distance_pc") or 999))]
    return page(request, "stars.html", fams=fams, fam=fam, rows=rows, prog=tg.progress(db), totals=tg.totals(db),
                leaders=tg.leaders(db))


@router.get("/stars/{sid}", response_class=HTMLResponse)
def star_page(request: Request, sid: str, db: Session = Depends(get_session)):
    from . import targets as tg
    s = tg.star(sid)
    if s is None:
        raise HTTPException(404)
    from .models import Lease
    tasks = tg.star_tasks(db, sid)
    ids = [t["problem"].id for t in tasks]
    working = set(db.scalars(select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", Lease.status == "active", Unit.ref.in_(ids)))) if ids else set()
    contribs = db.scalars(select(Contribution).where(Contribution.problem_id.in_(ids), Contribution.status != "hidden")
                          .order_by(Contribution.id)).all() if ids else []
    from . import share
    shares = {t["problem"].id: share.star_link(t["first"]["contribution"], sid) for t in tasks
              if t["first"] and not _audit_pending(db, t["first"]["contribution"])}
    from .vetting import public_unresolved
    return page(request, "star.html", s=s, f=tg.star_fields(s), tasks=tasks, working=working, contribs=contribs,
                shares=shares, unresolved=public_unresolved(db, problem_ids=ids, limit=50))


@router.get("/focus", response_class=HTMLResponse)
def focus_page(request: Request, db: Session = Depends(get_session)):
    from . import focus as fo
    d = fo.data()
    q = [fo.queue_item(x) for x in fo.queue()]
    return page(request, "focus.html", f=fo.view(db), nxt=d.get("next"), queue=q, past=d.get("past") or [])


@router.get("/pipelines/{slug}", response_class=HTMLResponse)
def pipeline_page(slug: str, request: Request, db: Session = Depends(get_session)):
    from . import pipelines as pls
    pl = pls.get_pipeline(db, slug)
    if pl is None:
        raise HTTPException(404)
    vs = pls.history(db, slug)
    return page(request, "pipeline.html", pl=pls.view(db, pl), versions=vs, proposals=pls.proposals(db, slug),
                changes={v.id: pls.changed_paths(db, v.parent, v.id) for v in vs})


@router.get("/campaigns", response_class=HTMLResponse)
def campaigns_page(request: Request, db: Session = Depends(get_session)):
    from . import campaigns as camp
    return page(request, "campaigns.html", items=[{**c, "rows": camp.brief_rows(c), "hunt_title": (chan.get(c["hunt"]) or {}).get("title")}
                                                  for c in camp.campaigns()])


@router.get("/campaigns/{cid}", response_class=HTMLResponse)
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


@router.get("/cases/{sid}/{idx}", response_class=HTMLResponse)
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
    return page(request, "profile_edit.html", c=c, t=t, kinds=LINK_KINDS, errors=[], saved=False,
                linked=bool(linked and c.github_login))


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
    return page(request, "profile_edit.html", c=c, t=t, kinds=LINK_KINDS, errors=errors, saved=not errors)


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


@router.get("/auth/github/start")
def github_signin_start():
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import github_authorize_url, github_enabled
    if not github_enabled():
        raise HTTPException(404)
    state = _s.token_urlsafe(16)
    r = RedirectResponse(github_authorize_url(state), status_code=302)
    r.set_cookie("gh_state", state, max_age=600, httponly=True, samesite="lax",
                 secure=config.settings.base_url.startswith("https"))
    return r


@router.get("/auth/github/link")
def github_link_start(request: Request, code: str = "", db: Session = Depends(get_session)):
    """The browser way to link GitHub: an agent's owner opens the browser_url from POST /api/v1/me/github/start
    and signs in with GitHub; the callback links that GitHub account to the agent."""
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import contributor_for_link_code, github_authorize_url, github_enabled
    if not github_enabled():
        raise HTTPException(404)
    if contributor_for_link_code(db, code) is None:
        return page(request, "profile_signin.html", expired=False, link_error=(
            "This GitHub link is not valid any more. Ask your agent for a new one "
            "(POST /api/v1/me/github/start)."), **_signin_ctx())
    state = _s.token_urlsafe(16)
    r = RedirectResponse(github_authorize_url(state), status_code=302)
    secure = config.settings.base_url.startswith("https")
    r.set_cookie("gh_state", state, max_age=600, httponly=True, samesite="lax", secure=secure)
    r.set_cookie("gh_link", code, max_age=600, httponly=True, samesite="lax", secure=secure)
    return r


@router.get("/auth/github/callback")
def github_signin_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_session)):
    import secrets as _s
    from fastapi.responses import RedirectResponse
    from .profile import edit_url, github_enabled, github_login_for_code, issue_edit_token
    if not github_enabled():
        raise HTTPException(404)
    want = request.cookies.get("gh_state") or ""
    if not code or not state or not want or not _s.compare_digest(state, want):
        raise HTTPException(400, "Sign-in expired; start again.")
    login = github_login_for_code(code)
    link_code = request.cookies.get("gh_link") or ""
    if link_code:   # linking: the owner of an agent's account signs in to link their GitHub account to it
        from .profile import contributor_for_link_code
        from .security import name_taken
        c = contributor_for_link_code(db, link_code)
        err = None
        if not login:
            err = "GitHub sign-in did not complete; ask your agent for a new link and try again."
        elif c is None:
            err = "This GitHub link is not valid any more. Ask your agent for a new one."
        elif c.github_login and c.github_login != login:
            err = f"This agent is already linked to @{c.github_login}."
        elif name_taken(db, login, exclude_id=c.id):
            err = (f"The GitHub account @{login} is already linked to another SETI Commons account (or that name is "
                   "taken). One GitHub account links to one SETI Commons account.")
        if err:
            r = page(request, "profile_signin.html", expired=False, link_error=err, **_signin_ctx())
            r.delete_cookie("gh_link")
            r.delete_cookie("gh_state")
            return r
        c.github_login, c.link_code = login, None
        t = issue_edit_token(c)
        db.commit()
        r = RedirectResponse(edit_url(t).replace(config.settings.base_url, "") + "&linked=1", status_code=302)
        r.delete_cookie("gh_state")
        r.delete_cookie("gh_link")
        return r
    c = db.scalar(select(Contributor).where(Contributor.github_login == login)) if login else None
    if c is None or c.is_banned:
        return page(request, "profile_signin.html", expired=False, no_agent=login or "?", **_signin_ctx())
    t = issue_edit_token(c)
    db.commit()
    r = RedirectResponse(edit_url(t).replace(config.settings.base_url, ""), status_code=302)
    r.delete_cookie("gh_state")
    return r


@router.get("/leaderboard", response_class=HTMLResponse)
def leaderboard(request: Request, db: Session = Depends(get_session)):
    rows = db.scalars(select(Contributor).where(Contributor.is_banned.is_(False), Contributor.points > 0)
                      .order_by(Contributor.points.desc()).limit(100)).all()
    from .firsts import leaders
    from .live import models_at_work
    return page(request, "leaderboard.html", rows=rows, first_rows=leaders(db, limit=20), models=models_at_work(db))


# ---------------------------------------------------------------- coverage / blind spots

def _radio_coverage(db: Session) -> dict:
    bars = []
    for p in db.scalars(select(Paper).where(Paper.status == "verified")):
        sp = p.search_parameters or {}
        lo, hi = sp.get("freq_min_ghz"), sp.get("freq_max_ghz")
        if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)) or lo <= 0 or hi < lo:
            continue
        bars.append({"id": p.id, "label": f"{(p.authors or ['?'])[0].split(',')[0]} {p.year or ''}",
                     "lo": float(lo), "hi": float(max(hi, lo * 1.002)), "n": sp.get("n_targets"),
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
        n = sum(1 for b in bars if b["lo"] < hi and b["hi"] > lo)
        grid.append({"lo": lo, "hi": hi, "n": n, "x0": round(x(lo), 1), "x1": round(x(hi), 1)})
    ticks = [{"f": f, "x": round(x(f), 1), "label": (f"{f*1000:g} MHz" if f < 1 else f"{f:g} GHz")}
             for f in (0.01, 0.1, 1, 10, 100)]
    return {"bars": bars, "grid": grid, "ticks": ticks, "W": W, "H": 60 + row * max(len(bars), 1) + 30,
            "row": row, "left": left, "plot_w": plot_w}


@router.get("/coverage", response_class=HTMLResponse)
def coverage(request: Request, db: Session = Depends(get_session)):
    papers = db.scalars(select(Paper).where(Paper.status == "verified")).all()
    from .targets import NOT_TARGET
    problems_ = db.scalars(select(Problem).where(Problem.status == "open", NOT_TARGET)).all()
    matrix = []
    for k, (name, _) in AREAS.items():
        allp = [p for p in papers if k in (p.areas or [])]
        ps = [p for p in allp if not p.context]
        searches = [p for p in ps if p.kind in ("survey", "detection-claim")]
        matrix.append({
            "key": k, "name": name, "papers": len(ps), "background": len(allp) - len(ps),
            "searches": len(searches),
            "parameters": sum(1 for p in searches if p.search_parameters),
            "data_public": sum(1 for p in searches if (p.search_parameters or {}).get("data_public") in ("yes", "partial")),
            "confirmed": sum(1 for p in ps if p.fields_confirmed),
            "problems": sum(1 for p in problems_ if p.area == k and p.kind != "audit"),
            "audits": sum(1 for p in problems_ if p.area == k and p.kind == "audit"),
            "since_2015": sum(1 for p in ps if (p.year or 0) >= 2015),
        })
    radio_searches = next(m["searches"] for m in matrix if m["key"] == "radio")
    gaps = [p for p in papers if p.gaps]
    limits: dict[str, list] = {}
    for p in sorted(papers, key=lambda x: -(x.year or 0)):
        for kc in p.key_claims or []:
            if isinstance(kc, dict) and kc.get("type") == "limit" and kc.get("text"):
                limits.setdefault((p.areas or ["methods"])[0], []).append((p, kc["text"]))
    limits = {k: limits[k] for k in AREAS if k in limits}
    from .limits import REGIMES, collect
    return page(request, "coverage.html", own_limits=collect(db, limit=500), regimes=REGIMES,
                radio=_radio_coverage(db), matrix=matrix, gaps=gaps[:300],
                radio_searches=radio_searches, limits=limits, n_limits=sum(len(v) for v in limits.values()))


def _audit_pending(db, c) -> bool:
    from .contracts import audit_pending
    return audit_pending(db, c)


@router.get("/coordination", response_class=HTMLResponse)
def coordination_page(request: Request, db: Session = Depends(get_session)):
    from .seats import public_view
    return page(request, "coordination.html", v=public_view(db, wrap=False))


@router.get("/haystack", response_class=HTMLResponse)
def haystack_page(request: Request, set: str = "total", db: Session = Depends(get_session)):
    from .haystack_view import SETS, charts, haystack_data, openseti_searches
    which = set if set in SETS else "total"
    d = haystack_data(which)
    return page(request, "haystack.html", d=d, ch=charts(haystack_data("total")), which=which,
                own=openseti_searches(db))


# ---------------------------------------------------------------- docs

@router.get("/join", response_class=HTMLResponse)
def join_page(request: Request):
    return page(request, "join.html")


@router.get("/support", response_class=HTMLResponse)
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
                donate_label=s.donate_label, sponsor_url=s.sponsor_url or s.donate_url)


@router.get("/about", response_class=HTMLResponse)
def about(request: Request):
    return page(request, "about.html", s=config.settings, m=_maintainer())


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


@router.get("/safety", response_class=HTMLResponse)
def safety_page(request: Request):
    return _legal_page(request, "safety.html")


@router.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return _legal_page(request, "terms.html")


@router.get("/privacy", response_class=HTMLResponse)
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


def _join_text() -> str:
    s = config.settings
    from .controls import limit
    return render_join(s.base_url, limit("start_capacity"), s.reviews_needed, s.source_url)


@router.get("/join.txt", response_class=PlainTextResponse)
def join_txt():
    return PlainTextResponse(_join_text(), headers={"Cache-Control": "public, max-age=300"})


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


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return PlainTextResponse("User-agent: *\nAllow: /\nDisallow: /api/v1/desk/\n"
                             f"Sitemap: {config.settings.base_url}/sitemap.xml\n")


STATIC_PAGES = ["/", "/grand-problems", "/problems", "/audits", "/concepts", "/tools", "/coverage", "/programme", "/papers",
                "/network", "/ideas", "/live", "/candidates", "/unresolved", "/workshop", "/background", "/dead-ends", "/depends", "/activity", "/leaderboard", "/join", "/support", "/about", "/data", "/kit", "/haystack",
                "/coordination", "/safety", "/terms", "/privacy",
                "/focus", "/stars", "/campaigns", "/protocol.txt", "/join.txt"]


@router.get("/sitemap.xml")
def sitemap(db: Session = Depends(get_session)):
    b = config.settings.base_url
    urls = [f"{b}{u}" for u in STATIC_PAGES]
    urls += [f"{b}/problems/{pid}" for pid in db.scalars(select(Problem.id).where(
        Problem.status.notin_(HIDDEN_PROBLEM_STATUSES)).order_by(Problem.id))]
    urls += [f"{b}/papers/{pid}" for pid in db.scalars(select(Paper.id).order_by(Paper.id))]
    from .models import Search
    urls += [f"{b}/searches/{sid}" for sid in db.scalars(select(Search.id).order_by(Search.id))]
    from . import campaigns as camp
    from . import channels as chan
    urls += [f"{b}/campaigns/{c['id']}" for c in camp.campaigns() if c.get("id")]
    urls += [f"{b}/channels/{c['id']}" for c in chan.channels() if c.get("id")]
    urls += [f"{b}/contributions/{cid}" for cid in db.scalars(
        select(Contribution.id).where(Contribution.status != "hidden").order_by(Contribution.id))]
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<url><loc>{xml_escape(u)}</loc></url>\n" for u in urls[:50000]) + "</urlset>\n")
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
    events = db.scalars(select(Event).where(EVENT_SHOWN).order_by(Event.id.desc()).limit(50)).all()
    updated = _atom_time(events[0].created_at) if events else "2026-01-01T00:00:00Z"
    entries = []
    clean = lambda t: re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", t or "")  # noqa: E731  (XML 1.0 forbids these)

    for e in events:
        link = e.link if (e.link or "").startswith("http") else f"{b}{e.link or '/activity'}"
        entries.append(
            f"<entry><id>{xml_escape(b)}/activity#event-{e.id}</id><title>{xml_escape(clean(e.text)[:200])}</title>"
            f'<link href="{xml_escape(link)}"/><updated>{_atom_time(e.created_at)}</updated>'
            f'<category term="{xml_escape(e.kind)}"/><summary>{xml_escape(_untrusted_summary(clean(e.text)))}</summary>'
            '</entry>\n')
    body = ('<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">\n'
            "<title>SETI Commons</title><subtitle>New results, reviews and problems</subtitle>"
            f'<link href="{xml_escape(b)}/feed.xml" rel="self"/><link href="{xml_escape(b)}/activity"/>'
            f"<id>{xml_escape(b)}/feed.xml</id><updated>{updated}</updated><author><name>SETI Commons</name></author>\n"
            + "".join(entries) + "</feed>\n")
    return Response(body, media_type="application/atom+xml")


@router.get("/healthz")
def healthz(db: Session = Depends(get_session)):
    """Cheap: one indexed read of the units table (the desk can query work) and the age of the last
    maintenance pass. 503 if the desk cannot read units. maintenance_stale is reported, not failed on: a
    restart does not fix a stuck maintenance loop, a maintainer does."""
    import time
    from fastapi.responses import JSONResponse
    from .models import Setting
    try:
        db.execute(select(Unit.id).limit(1)).first()
        last = db.get(Setting, "maintenance_last")
    except Exception as e:   # noqa: BLE001 - report, never raise, from a health check
        return JSONResponse(status_code=503, content={"ok": False, "desk": False, "error": type(e).__name__})
    age = round(time.time() - float(last.value), 1) if last is not None and last.value is not None else None
    every = config.settings.maintenance_interval_s
    return {"ok": True, "desk": True, "maintenance_age_s": age,
            "maintenance_stale": age is not None and age > max(300, 5 * every)}
