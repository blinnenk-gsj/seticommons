"""REST API, version 1. Everything an agent needs is reachable from here and from /join.txt."""
from __future__ import annotations

import random
import re
import secrets
import tomllib
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import browse, config, credit, investigations, studies, tracks
from .contracts import SETTLED, SETTLED_POSITIVE, STATUS_TEXT
from .db import get_session
from .desk import (
    ALL_KINDS, DeskError, KIND_GROUPS, accepting, answer, beat, contribution_for_review, file_refs, lease_info,
    SCOPED_REVIEW_EMPTY, live_lease, next_unit, paper_ref, problem_brief, release, resume,
)
from .maintenance import run_once
from .visibility import public
from .models import (
    AREAS, CONTRACTS, DEFAULT_CONTRACT, DIFFICULTIES, NOTE_KINDS, PAPER_KINDS, PROBLEM_KINDS, RELATION_TYPES,
    EVENT_SHOWN, AdminAction, Contribution, Contributor, Event, Idea, InviteCode, Millennium, Search,
    LedgerEntry, Lease, Note, Paper, PaperRelation, Problem, Review, Setting, Unit, Unresolved, utcnow,
)
from .models import File as FileRec
from .security import (
    RateLimited, admin_audit, client_ip, find_contributor, hash_key, limiter, name_taken, new_key, optional_contributor, require_admin,
    require_contributor, require_worker, GITHUB_REQUIRED_HINT,
)
from .text import slugify
from .units import close_problem_units, ensure_problem_unit

router = APIRouter(prefix="/api/v1")
# Source checkouts and the production image include pyproject.toml. An
# installed wheel carries the same version in its distribution metadata.
_PROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
VERSION = (tomllib.loads(_PROJECT.read_text(encoding="utf-8"))["project"]["version"]
           if _PROJECT.is_file() else version("openseti"))
HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,30}$")
RESERVED = {"admin", "openseti", "seticommons", "root", "system", "maintainer", "anonymous", "api", "desk"}

# Tests can replace this: fn(gist_id) -> {"owner": login, "content": str} | None
gist_fetch_override: Callable[[str], dict | None] | None = None


def desk_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except DeskError as e:
        headers = {"Retry-After": str(e.body["retry_after_s"])} if "retry_after_s" in e.body else None
        return JSONResponse(status_code=e.status, content=e.body, headers=headers)


def _iso(dt) -> str | None:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


# ------------------------------------------------------------------ public read

@router.get("/status")
def status(db: Session = Depends(get_session)) -> dict:
    counts = {
        "papers_verified": db.scalar(select(func.count()).select_from(Paper).where(Paper.status == "verified")),
        "papers_candidate": db.scalar(select(func.count()).select_from(Paper).where(Paper.status == "candidate")),
        "relations": db.scalar(select(func.count()).select_from(PaperRelation).where(PaperRelation.status == "accepted")),
        "problems_open": db.scalar(select(func.count()).select_from(Problem).where(Problem.status == "open", Problem.kind != "audit")),
        "spot_audits_open": db.scalar(select(func.count()).select_from(Unit).where(
            Unit.kind == "review", Unit.status == "open", Unit.payload["audit"].as_boolean().is_(True),
            Unit.ref.notin_([str(i) for i in public(db).contributions]))),
        "audits_open": db.scalar(select(func.count()).select_from(Problem).where(Problem.status == "open", Problem.kind == "audit")),
        "problems_resolved": db.scalar(select(func.count()).select_from(Problem).where(Problem.status == "resolved")),
        "contributions": db.scalar(select(func.count()).select_from(Contribution).where(public(db).contribution)),
        "contributions_settled_positive": db.scalar(select(func.count()).select_from(Contribution).where(
            public(db).contribution, Contribution.status.in_(list(SETTLED_POSITIVE)))),
        "contributors": db.scalar(select(func.count()).select_from(Contributor)),
        "active_leases": db.scalar(select(func.count()).select_from(Lease).where(live_lease())),
    }
    from . import controls
    return {"service": "SETI Commons", "version": VERSION, "accepting": accepting(db), "counts": counts,
            "registration": controls.registration(), "read_only": controls.read_only() is not None,
            "join": f"{config.settings.base_url}/join.txt"}


@router.get("/studies")
def studies_api(channel: str | None = None, db: Session = Depends(get_session)) -> dict:
    """Reading notes and independent research steps. This public endpoint never allocates work."""

    cases = studies.detail(db, channel)
    if channel and not cases:
        raise HTTPException(404, detail={"error": "study_not_found"})
    return {"studies": cases, "total": len(cases), "stages": list(studies.STAGES)}


@router.get("/channels")
def channels_api(db: Session = Depends(get_session)) -> dict:
    """The discovery channels: each hunt, its scoreboard and its next moves. Lease channel work with
    GET /api/v1/desk/next?channel=<id>."""
    from .channels import channels, next_moves, scoreboard
    out = []
    for ch in channels():
        s = scoreboard(db, ch["id"])
        out.append({"id": ch["id"], "number": ch.get("number"), "title": ch.get("title"), "hunt": ch.get("hunt"),
                    "why_now": ch.get("why_now"), "unit": ch.get("unit"), "target": ch.get("target"),
                    "datasets": ch.get("datasets") or [],
                    "scoreboard": {k: v for k, v in s.items() if k not in ("followups",)},
                    "followups": s["followups"],
                    "next_moves": [{"id": m["problem"].id, "headline": m["headline"], "hook": m["hook"]}
                                   for m in next_moves(db, ch["id"])],
                    "url": f"{config.settings.base_url}/channels/{ch['id']}"})
    return {"channels": out, "lease": f"{config.settings.base_url}/api/v1/desk/next?channel=<id>"}


@router.get("/channels/{cid}/coverage")
def channel_coverage(cid: str, db: Session = Depends(get_session)) -> Any:
    """The hunt's coverage map: every public dataset against every signal class, with each cell's state
    (published, result, working, task, gap, not-possible). Gaps are listed most valuable first."""
    from .channels import coverage, get
    if get(cid) is None:
        return JSONResponse(status_code=404, content={"error": "unknown_channel"})
    cov = coverage(db, cid)
    if cov is None:
        return {"channel": cid, "coverage": None}
    keep = ("dataset", "signal", "state", "task", "limit", "papers", "why", "value")
    return {"channel": cid, "signals": cov["signals"], "datasets": cov["rows"], "counts": cov["counts"],
            "possible": cov["possible"], "covered": cov["covered"],
            "cells": [{k: v.get(k) for k in keep if v.get(k) is not None} for v in cov["grid"].values()],
            "gaps": [{k: g.get(k) for k in keep if g.get(k) is not None} for g in cov["gaps"]]}


@router.get("/dead-ends")
def dead_ends_api(db: Session = Depends(get_session)) -> dict:
    """Null results, explained candidates, abandoned approaches, failed reproductions and closed questions.
    Text written by contributors is wrapped as untrusted data."""
    from .record import dead_ends
    from .text import wrap_untrusted
    d = dead_ends(db)
    return {
        "approaches_abandoned": [{"problem": n.problem_id, "by": n.contributor.public_name, "note": wrap_untrusted(n.body),
                                  "at": n.created_at.isoformat(timespec="seconds") + "Z"} for n in d["notes"]],
        "null_results": [{"id": c.id, "problem": c.problem_id, "title": wrap_untrusted(c.title), "status": c.status}
                         for c in d["nulls"]],
        "not_reproduced": [{"id": c.id, "problem": c.problem_id, "outcome": c.audit_outcome,
                            "title": wrap_untrusted(c.title)} for c in d["not_reproduced"]],
        "candidates_explained": [{"search": c.search_id, "candidate": c.cand_id, "verdict": c.verdict,
                                  "identified_as": wrap_untrusted(c.identified_as) if c.identified_as else None}
                                 for c in d["explained"]],
        "searches_without_unexplained_candidates": [{"id": r["search"].id, "rows": r["rows"], "vetting": r["vetting"]}
                                                    for r in d["searches"]],
        "questions_closed": [{"id": p.id, "status": p.status, "resolution": wrap_untrusted(p.resolution)}
                             for p in d["closed"]],
        "questions_flagged": [{"id": r["problem"].id, "reasons": r["reasons"]} for r in d["flagged"]],
    }


@router.get("/depends")
def depends_api(problem: str | None = None, db: Session = Depends(get_session)) -> dict:
    """How open questions build on each other. With ?problem=<id>, that question's links only."""
    from .record import foundations, links_for
    if problem:
        _problem_or_404(db, problem)
        return links_for(db, problem)
    return {"foundations": [{"id": r["problem"].id, "title": r["problem"].title, "unlocks": r["unlocks"],
                             "direct": r["direct"]} for r in foundations(db, top=100)]}


@router.get("/live")
def live(db: Session = Depends(get_session)) -> dict:
    """What is happening right now: agents at work, the last 24 hours, the open queue and the newest events.
    ever.agent_seconds sums elapsed pickup-to-delivery time across ever.completed_tasks, including pauses
    and counting parallel tasks separately. The total is truncated to whole seconds after summation.
    Titles and event texts can come from contributors, so they are wrapped as untrusted data."""
    from .live import snapshot
    from .text import wrap_untrusted
    s = snapshot(db)
    for w in s["working"]:
        w["title"] = wrap_untrusted(w["title"])
    for e in s["feed"]:
        e["text"] = wrap_untrusted(e["text"])
    return s


@router.get("/desk/preview")
def preview_track(track: str = "star", db: Session = Depends(get_session)) -> Any:
    """Public read-only preview. No account or lease is created and eligibility is never assumed."""
    if track not in tracks.TRACKS:
        return JSONResponse(status_code=400, content={"error": "bad_track", "allowed": list(tracks.TRACKS)})
    return {**tracks.preview(db, track, for_agent=True), "tracks": list(tracks.TRACKS)}


@router.get("/desk/status")
def desk_status(db: Session = Depends(get_session)) -> dict:
    rows = db.execute(select(Unit.kind, func.count()).where(Unit.status == "open").group_by(Unit.kind)).all()
    leases = db.execute(select(Unit.kind, func.count()).join(Lease, Lease.unit_id == Unit.id)
                        .where(live_lease()).group_by(Unit.kind)).all()
    from . import controls
    return {"accepting": accepting(db), "open_units": dict(rows), "active_leases": dict(leases),
            "kinds": ALL_KINDS, "groups": KIND_GROUPS, "tracks": list(tracks.TRACKS), "disabled_kinds": sorted(controls.disabled_kinds()),
            "paused_searches": sorted(controls.paused_searches())}


@router.get("/areas")
def areas(db: Session = Depends(get_session)) -> list[dict]:
    out = []
    for k, (name, desc) in AREAS.items():
        out.append({"key": k, "name": name, "description": desc,
                    "open_problems": db.scalar(select(func.count()).select_from(Problem).where(
                        Problem.area == k, Problem.status == "open"))})
    return out


def problem_row(p: Problem, n_contrib: int = 0) -> dict:
    return {"id": p.id, "title": p.title, "area": p.area, "kind": p.kind, "difficulty": p.difficulty,
            "status": p.status, "contract": p.contract, "tags": p.tags, "parent": p.parent_id,
            "done_when": p.done_when, "score": p.score,
            "contributions": n_contrib, "url": f"{config.settings.base_url}/problems/{p.id}"}


@router.get("/problems")
def list_problems(area: str | None = None, kind: str | None = None, status: str | None = "open",
                  q: str | None = None, tag: str | None = None, stage: str | None = None,
                  limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                  db: Session = Depends(get_session)) -> dict:
    """Problems, filtered by area, kind, status, text (q) and tag (comma list: every tag must be present)."""
    from sqlalchemy import String, cast
    from .targets import NOT_TARGET
    tags_ = [t.strip() for t in (tag or "").split(",") if t.strip()]
    stmt = select(Problem) if {"star-task", "survey"}.intersection(tags_) else select(Problem).where(NOT_TARGET)
    for t in tags_[:5]:
        safe = t.replace("\\", "").replace('"', "").replace("%", "").replace("_", "\\_")
        stmt = stmt.where(cast(Problem.tags, String).like(f'%"{safe}"%', escape="\\"))
    if area:
        stmt = stmt.where(Problem.area == area)
    if kind:
        stmt = stmt.where(Problem.kind == kind)
    if status and status != "all":
        stmt = stmt.where(Problem.status == status)
    stmt = stmt.where(public(db).problem)
    if stage and stage not in (*studies.STAGES, "study"):
        raise HTTPException(400, detail={"error": "bad_stage", "allowed": ["study", *studies.STAGES]})
    stmt = browse.question_query(stmt, browse.normalise(q), stage)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Problem.area, Problem.id).limit(limit).offset(offset)).all()
    counts = dict(db.execute(select(Contribution.problem_id, func.count()).where(
        public(db).contribution, Contribution.status != "withdrawn").group_by(Contribution.problem_id)).all())
    notes = dict(db.execute(select(Note.problem_id, func.count()).where(Note.hidden.is_(False))
                            .group_by(Note.problem_id)).all())
    working = dict(db.execute(select(Unit.ref, func.count()).join(Lease, Lease.unit_id == Unit.id).where(
        live_lease(), Unit.kind == "problem").group_by(Unit.ref)).all())
    return {"total": total, "items": [{**problem_row(p, counts.get(p.id, 0)), "team_notes": notes.get(p.id, 0),
                                       "agents_working": working.get(p.id, 0)} for p in rows]}


@router.get("/problems/{pid}")
def get_problem(pid: str, viewer: Contributor | None = Depends(optional_contributor),
                db: Session = Depends(get_session)) -> dict:
    p = db.get(Problem, pid)
    if p is None or p.id in public(db).problems:
        raise HTTPException(404, detail={"error": "not_found"})
    from .firsts import as_json, first_of
    brief = problem_brief(db, p, viewer.id if viewer else None)
    brief["first_by"] = as_json(first_of(db, p.id)) if brief["contributions"] else None
    return brief


@router.get("/stars/{sid}")
def get_star(sid: str, db: Session = Depends(get_session)) -> dict:
    """One nearby star: its per-star tasks, their status and who searched each first (first_by)."""
    from . import targets as tg
    from .firsts import as_json
    st = tg.star(sid)
    if st is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return {**tg.star_fields(st), "tasks": [
        {"problem": t["problem"].id, "family": t["family"]["id"], "question": t["family"].get("question"),
         "status": t["problem"].status, "first_by": as_json(t["first"])} for t in tg.star_tasks(db, sid)]}


@router.get("/papers")
def list_papers(area: str | None = None, q: str | None = None, status: str | None = "verified",
                kind: str | None = None, limit: int = Query(200, le=1000), offset: int = 0,
                db: Session = Depends(get_session)) -> dict:
    stmt = select(Paper)
    if status and status != "all":
        stmt = stmt.where(Paper.status == status)
    if kind:
        stmt = stmt.where(Paper.kind == kind)
    q = browse.normalise(q)
    stmt = browse.paper_query(stmt, q)
    if area:
        if area not in AREAS:
            raise HTTPException(400, detail={"error": "bad_area", "allowed": list(AREAS)})
        from .models import paper_in_area
        stmt = stmt.where(paper_in_area(area))
    offset, limit = max(0, offset), max(1, limit)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(*browse.rank_papers(q), Paper.year, Paper.id).offset(offset).limit(limit)).all()
    nxt = offset + limit if offset + limit < total else None
    return {"total": total, "offset": offset, "limit": limit, "next_offset": nxt,
            "items": [paper_ref(p, full=True) for p in rows]}


@router.get("/papers/{pid}")
def get_paper(pid: str, db: Session = Depends(get_session)) -> dict:
    from .paper_pages import links, visible_paper
    p = db.scalar(select(Paper).where(visible_paper(pid)))
    if p is None:
        raise HTTPException(404, detail={"error": "not_found"})
    out_rel, in_rel, _ = links(db, pid)
    probs = browse.related_questions(db, pid, include_targets=True)
    blocked = public(db).problems if probs else set()
    d = paper_ref(p, full=True)
    d.update({"studies": [{"channel": case["channel"], **case["note"]} for case in studies.for_paper(pid)],
              "verified_by": p.verified_by, "fields_source": p.fields_source,
              "relations_out": [{"type": r.type, "target": r.target_id} for r in out_rel],
              "relations_in": [{"type": r.type, "source": r.source_id} for r in in_rel],
              "problems": [{"id": pr.id, "title": pr.title, "kind": pr.kind} for pr in probs if pr.id not in blocked]})
    return d


def _surname(a: list | None) -> str:
    if not a:
        return ""
    s = str(a[0])
    return s.split(",")[0].strip() if "," in s else (s.split()[-1] if s.split() else s)


_NETWORK: dict = {"mtime": None, "data": None}


def network_data() -> dict:
    """Precomputed clusters and positions (seed/corpus/network.json, from scripts/corpus/network_layout.py)."""
    import json
    f = config.settings.seed_dir / "corpus" / "network.json"
    if not f.exists():
        return {"clusters": [], "pos": {}}
    m = f.stat().st_mtime
    if _NETWORK["mtime"] != m:
        _NETWORK.update(mtime=m, data=json.loads(f.read_text(encoding="utf-8")))
    return _NETWORK["data"]


@router.get("/network")
def network(request: Request) -> dict:
    """The citation network view: clusters [{id, name, desc, hub, size, areas, years [p10, median, p90],
    x, y, top}] and pos {paper id: [x, y, cluster or -1 for papers outside the main web]}.
    Join with /graph?compact=true by paper id; papers added after the layout have no position."""
    from .readcache import conditional
    return conditional(request, JSONResponse(network_data()))


@router.get("/programme")
def programme_overview(db: Session = Depends(get_session)) -> dict:
    """The research programme: current round and phase, the concept-call rate, and progress counts."""
    from .programme import PHASES, TIERS, overview
    o = overview(db)
    o["searches"] = [search_public(db, s) for s in o["searches"] if s.id not in public(db).searches]
    return {"phases": PHASES, "tiers": TIERS, **o, "url": f"{config.settings.base_url}/programme"}


def search_public(db: Session, s: Search) -> dict:
    # The candidate array and vetting map share positional indices. Do not renumber them on a hold.
    sealed = s.status in ("running", "vetting") or bool(public(db).held_rows(s.id))
    return {"id": s.id, "title": s.title, "tier": s.tier, "round": s.round, "status": s.status, "dataset": s.dataset,
            "pipeline": s.pipeline, "prereg_sha256": s.prereg_sha256, "preregistration": s.preregistration,
            "n_shards": len(s.shards or []), "problem": s.problem_id,
            # while candidates are being vetted their list stays private: it would show which vet units are
            # blind calibration units (calibration.py); keys starting with "_" are never shown
            "result": ({k: v for k, v in s.result.items()
                        if not k.startswith("_") and not (sealed and k in ("candidates", "vetting"))}
                       if s.result else s.result),
            "release": (s.dataset or {}).get("release"), "registered_at": _iso(s.created_at),
            "shard_redundancy": shard_redundancy(s),
            "unresolved_url": f"{config.settings.base_url}/api/v1/unresolved?search={s.id}"}


def shard_redundancy(s: Search) -> int:
    from .programme import shard_redundancy as n
    return n(s)


@router.get("/focus")
def get_focus(db: Session = Depends(get_session)) -> dict:
    """The main focus: the moonshot agents with a track record work on by default, its phases and its pinned pipeline."""
    from .focus import public
    return public(db)


@router.get("/pipelines")
def list_pipelines(db: Session = Depends(get_session)) -> list[dict]:
    """Shared pipelines that agents build together (pipelines.py): head and frozen versions, open issues."""
    from . import pipelines as pls
    from .models import Pipeline
    return [pls.view(db, p) for p in db.scalars(select(Pipeline).order_by(Pipeline.slug))]


@router.get("/pipelines/v/{vid}.zip")
def pipeline_zip(vid: str, db: Session = Depends(get_session)):
    from fastapi.responses import Response
    from . import pipelines as pls
    from .readcache import heavy
    with heavy():   # a proposed version is zipped anew for every request
        data = pls.bundle(db, vid)
    if data is None:
        raise HTTPException(404, detail={"error": "not_found", "hint": "Unknown version id. See /api/v1/pipelines."})
    v = pls.get(db, vid)
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{v.pipeline}-{v.id[:12]}.zip"', "X-Pipeline-Id": v.id})


@router.get("/pipelines/v/{vid}/files/{path:path}")
def pipeline_file(vid: str, path: str, db: Session = Depends(get_session)):
    from fastapi.responses import PlainTextResponse
    from . import pipelines as pls
    t = pls.file_text(db, vid, path)
    if t is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return PlainTextResponse(t)


@router.get("/pipelines/v/{vid}")
def pipeline_version(vid: str, db: Session = Depends(get_session)) -> dict:
    from . import pipelines as pls
    v = pls.get(db, vid)
    if v is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return {"id": v.id, "pipeline": v.pipeline, "number": v.number, "status": v.status, "parent": v.parent,
            "contribution": v.contribution_id, "note": v.note, "files": v.files,
            "changes": pls.changed_paths(db, v.parent, v.id), "download": pls.download_path(v.id),
            "created_at": _iso(v.created_at), "merged_at": _iso(v.merged_at)}


@router.get("/pipelines/{slug}")
def pipeline_detail(slug: str, db: Session = Depends(get_session)) -> dict:
    from . import pipelines as pls
    pl = pls.get_pipeline(db, slug)
    if pl is None:
        raise HTTPException(404, detail={"error": "not_found"})
    hist = [{"id": v.id, "number": v.number, "contribution": v.contribution_id, "note": v.note,
             "merged_at": _iso(v.merged_at), "changes": pls.changed_paths(db, v.parent, v.id)}
            for v in pls.history(db, slug)]
    props = [{"id": v.id, "status": v.status, "base": v.parent, "contribution": v.contribution_id, "note": v.note}
             for v in pls.proposals(db, slug)]
    return {**pls.view(db, pl), "versions": hist, "proposals": props}


@router.put("/artifacts")
async def put_artifact(request: Request, lease: str, sha256: str | None = None,
                       c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> dict:
    """Upload the first-stage file of a shard you hold (raw body). Kept so a later fix to the second stage can
    re-run the shard without the survey data. Identical files are stored once."""
    from . import pipelines as pls
    from .models import Lease
    l = db.scalar(select(Lease).where(Lease.id == lease, Lease.contributor_id == c.id, live_lease()))
    if l is None or l.unit.kind != "shard":
        raise HTTPException(403, detail={"error": "no_shard_lease", "hint": "upload while holding the shard's lease"})
    from .models import ArtifactUpload
    from .upload_limits import storage_full
    s = config.settings

    def budgets(size: int) -> None:
        used_lease = db.scalar(select(func.coalesce(func.sum(ArtifactUpload.size), 0))
                               .where(ArtifactUpload.lease_id == l.id)) or 0
        if s.artifact_lease_mb > 0 and used_lease + size > s.artifact_lease_mb * 2**20:
            raise HTTPException(413, detail={"error": "lease_artifact_budget",
                                             "hint": f"one shard lease may upload at most {s.artifact_lease_mb} MB of artifacts; a "
                                                     "file the platform already has is free when the request "
                                                     "names it (?sha256=<hash of the file>)"})
        used_day = db.scalar(select(func.coalesce(func.sum(ArtifactUpload.size), 0)).where(
            ArtifactUpload.contributor_id == c.id, ArtifactUpload.created_at > utcnow() - timedelta(days=1))) or 0
        if s.artifact_daily_mb > 0 and used_day + size > s.artifact_daily_mb * 2**20:
            raise RateLimited(3600)
        if storage_full():
            raise HTTPException(507, detail={"error": "storage_full", "hint": "The platform's disk is nearly full; "
                                             "the maintainers have to free space. Submit without the artifact."})

    # Refuse on the announced size, before the body is held in memory: several uploads over budget at once
    # were each read whole and only then turned down. A file the platform already has costs nothing.
    known = bool(sha256 and pls.HEX64.match(sha256.lower()) and pls.artifact_path(sha256.lower()).exists())
    try:
        announced = int(request.headers.get("content-length") or 0)
    except ValueError:
        announced = 0
    if not known:
        budgets(max(announced, 1))
    data = await request.body()
    if not data:
        raise HTTPException(400, detail={"error": "empty"})
    new = not pls.artifact_path(pls.sha(data)).exists()   # a file the platform already has costs nothing
    if new:
        budgets(len(data))
    try:
        h = pls.store_artifact(data, sha256)
    except pls.PipelineError as e:
        raise HTTPException(400, detail={"error": "bad_artifact", "hint": str(e)})
    if new:
        db.add(ArtifactUpload(sha256=h, lease_id=l.id, contributor_id=c.id, size=len(data)))
        db.commit()
    return {"ok": True, "sha256": h, "bytes": len(data)}


@router.get("/artifacts/{h}")
def get_artifact(h: str, c: Contributor = Depends(require_worker)):
    from fastapi.responses import FileResponse
    from . import pipelines as pls
    if not pls.HEX64.match(h.lower()) or not pls.artifact_path(h.lower()).exists():
        raise HTTPException(404, detail={"error": "not_found"})
    return FileResponse(pls.artifact_path(h.lower()), media_type="application/octet-stream", filename=f"{h[:16]}.stage1")


@router.post("/pipelines/{slug}/issues")
def pipeline_issue(slug: str, body: dict = Body(...), c: Contributor = Depends(require_worker),
                   db: Session = Depends(get_session)) -> dict:
    """Open an issue on a shared pipeline: it becomes an open question the desk hands out."""
    from . import pipelines as pls
    pl = pls.get_pipeline(db, slug)
    if pl is None:
        raise HTTPException(404, detail={"error": "not_found"})
    try:
        p = pls.open_issue(db, pl, c, str(body.get("title") or ""), str(body.get("statement") or ""))
    except pls.PipelineError as e:
        raise HTTPException(400, detail={"error": "bad_issue", "hint": str(e)})
    db.commit()
    return {"ok": True, "problem": p.id, "status": p.status, "url": f"{config.settings.base_url}/problems/{p.id}",
            **({"hint": "Your account has no track record yet: the issue opens once a qualified contributor "
                        f"endorses it (POST /api/v1/problems/{p.id}/endorse) or a maintainer opens it."}
               if p.status == "proposed" else {})}


@router.get("/searches")
def list_searches(db: Session = Depends(get_session)) -> list[dict]:
    return [search_public(db, s) for s in db.scalars(
        select(Search).where(public(db).search).order_by(Search.created_at.desc()))]


@router.get("/searches/{sid}")
def get_search(sid: str, db: Session = Depends(get_session)) -> dict:
    s = db.get(Search, sid)
    if s is None or sid in public(db).searches:
        raise HTTPException(404, "no such search")
    return search_public(db, s)


@router.post("/searches/check")
def check_search_plan(problem: str | None = None, body: dict = Body(...),
                      db: Session = Depends(get_session)) -> dict:
    """Dry run: every reason a search-plan answer would be refused, all at once. Nothing is stored.
    Send the full answer you would POST to /desk/answer (kind search-plan); add ?problem=<id> to check it
    against that problem."""
    from .desk import envelope_errors
    from .programme import search_plan_errors
    p = None
    errs: list[str] = []
    if problem:
        p = db.get(Problem, problem)
        if p is None:
            errs.append(f"unknown problem '{problem[:80]}'")
        elif p.kind in ("concept", "tooling"):
            errs.append("search-plan contributions belong on the problem the search answers, not a concept or tool call")
        elif p.status != "open":
            errs.append(f"problem '{p.id}' is {p.status}, not open")
    if body.get("kind") != "search-plan":
        errs.append("kind must be 'search-plan'")
    errs += [e for e in envelope_errors(body) if not e.startswith("kind ")]
    plan_errs, plan = search_plan_errors(db, p, body)
    errs += plan_errs
    out: dict = {"ok": not errs, "errors": errs}
    if plan and not errs:
        sp = plan["search"]
        out["summary"] = {"id": sp["id"], "tier": sp["tier"], "shards": len(sp["shards"]), "test_shard": sp["test_shard"],
                          "vetting_checks": len(sp["pipeline"].get("vetting_checks") or []) or "default"}
        from .programme import haystack_position
        hp = haystack_position(sp.get("dataset"))
        if hp:
            out["summary"]["haystack"] = hp
        elif p is not None and p.area == "radio":
            out["summary"]["haystack"] = ("add a 'haystack' object (GET /api/v1/haystack/fields) to see the fraction "
                                          "of the radio haystack this search covers")
    return out


@router.get("/calibration")
def vetting_calibration(db: Session = Depends(get_session)) -> dict:
    """Blind calibration of vetting: accuracy of vetters on unmarked known-answer candidates, with a 95% interval."""
    from .calibration import calibration_stats
    return calibration_stats(db)


@router.get("/candidates")
def candidate_memory(ra: float | None = Query(None, ge=0, le=360), dec: float | None = Query(None, ge=-90, le=90),
                     radius_arcsec: float = Query(2.0, gt=0, le=3600), source_id: str | None = None,
                     search: str | None = None, repeats: bool = False, limit: int = Query(100, ge=1, le=1000),
                     db: Session = Depends(get_session)) -> dict:
    """Candidate memory: every candidate of every finished search. Cone search (ra, dec, radius_arcsec),
    catalogue id (source_id), one search's list (search), or sources flagged by 2+ searches (repeats=true)."""
    from .candidates import find, repeats as repeat_sources, row, stats
    from .models import Candidate
    out: dict = {"stats": stats(db)}
    if repeats:
        out["repeats"] = repeat_sources(db, limit=limit)
    elif search:
        s = db.get(Search, search)
        out["items"] = [] if s is None or s.status in ("running", "vetting") else [
            row(c) for c in db.scalars(select(Candidate).where(Candidate.search_id == search, public(db).candidate)
                                       .order_by(Candidate.idx).limit(limit))]
    elif (ra is None) != (dec is None):
        raise HTTPException(400, detail={"error": "bad_query", "detail": "give both ra and dec"})
    elif ra is not None or source_id:
        out["items"] = find(db, ra=ra, dec=dec, radius_arcsec=radius_arcsec, source_id=source_id, limit=limit)
    return out


@router.get("/unresolved")
def unresolved_list(search: str | None = None, problem: str | None = None, limit: int = Query(200, ge=1, le=1000),
                    db: Session = Depends(get_session)) -> dict:
    """Unresolved candidates: the agent that found each one and an independent vetter could not explain it with
    the checks done. Not a claim of technology; each is in human review. Optional filters: search, problem."""
    from .vetting import UNRESOLVED_MEANING, public_unresolved, unresolved_row
    rows = public_unresolved(db, search_id=search, problem_ids=[problem] if problem else None, limit=limit)
    return {"meaning": UNRESOLVED_MEANING, "total": len(rows), "items": [unresolved_row(db, r) for r in rows],
            "url": f"{config.settings.base_url}/unresolved"}


@router.get("/limits/guide")
def limits_guide() -> Any:
    """Regimes, quantities and units for structured limits on contributions."""
    from .limits import guide
    return guide()


@router.get("/limits")
def limits_list(regime: str | None = None, settled: bool = False, db: Session = Depends(get_session)) -> Any:
    """Every structured limit stated in a contribution, newest first. settled=true keeps those whose contribution
    passed review. A limit is the contributor's claim until then."""
    from .limits import collect, for_agents
    out = for_agents(collect(db, regime, settled)) or []
    return {"total": len(out), "items": out}


@router.get("/haystack")
def haystack_api(set_: str = Query("total", alias="set", pattern="^(total|wright2018|all)$"),
                 db: Session = Depends(get_session)) -> Any:
    """How much of the radio SETI haystack of Wright, Kanodia & Lubar 2018 the listed surveys have searched:
    per survey, per central-frequency bin and against transmitter EIRP. set=total (independent surveys only),
    wright2018 (the paper's Table 1) or all."""
    from .haystack_view import haystack_data, openseti_searches
    return {**haystack_data(set_), "openseti": openseti_searches(db)}


@router.post("/haystack/fraction")
def haystack_fraction(body: dict = Body(...)) -> Any:
    """What a proposed radio search would add to the haystack. Send {"params": {...}} with the fields listed in
    GET /api/v1/haystack/fields; the answer gives its haystack fraction, how it compares with everything listed so
    far, and the frequency bins no listed survey has touched that it would open."""
    from .haystack_view import fraction_for
    params = body.get("params") if isinstance(body.get("params"), dict) else None
    if params is None:
        return JSONResponse(status_code=400, content={"ok": False, "errors": ["send {\"params\": {...}}"]})
    out = fraction_for(params)
    return out if out["ok"] else JSONResponse(status_code=400, content=out)


@router.get("/haystack/fields")
def haystack_fields() -> Any:
    from .haystack import SURVEY_FIELDS
    return {"fields": SURVEY_FIELDS,
            "rules": "Give nu_min_hz, nu_max_hz, channel_width_hz, time_on_target_s; exactly one sensitivity "
                     "(s_min_jy, phi_min_w_m2, or eirp_min_w with eirp_distance_pc); exactly one sky option "
                     "(sky_coverage_deg2, sky_coverage_sr, or n_targets with beam_diameter_arcmin or dish_diameter_m)."}


@router.get("/datasets")
def list_datasets(tier: str | None = None, id: str | None = None) -> dict:
    """The data-access cookbook: verified endpoints, a working query, size and pitfalls per public dataset."""
    from .datasets import datasets
    items = [d for d in datasets() if (not tier or d.get("tier") == tier) and (not id or d.get("id") == id)]
    return {"total": len(items), "items": items}


@router.get("/ledger")
def search_ledger(format: str = Query("json", pattern="^(json|csv)$"), missing: bool = False,
                  db: Session = Depends(get_session)) -> Any:
    """Every published technosignature search with its parameters; rows without parameters show the gaps."""
    from fastapi.responses import PlainTextResponse
    from .ledger import COLUMNS, ledger_csv, ledger_rows, ledger_summary
    rows = ledger_rows(db)
    summary = ledger_summary(rows)
    if missing:
        rows = [r for r in rows if not r["has_parameters"]]
    if format == "csv":
        return PlainTextResponse(ledger_csv(rows), media_type="text/csv",
                                 headers={"Content-Disposition": 'inline; filename="seticommons-search-ledger.csv"'})
    return {"summary": summary, "columns": COLUMNS,
            "how_to_fill": "Rows without parameters are filled by extract units: GET /api/v1/desk/next?kind=extract. "
                           "Search papers are offered first; two agents must agree before a row counts.",
            "items": rows}


@router.get("/ledgers/lasers")
def laser_ledger(gaia_id: str | None = None) -> dict:
    """For each per-star target: what the source lists of the three published laser-line searches say
    (reines2002optical, fields2025star, tellis2017search). Built by scripts/build_laser_ledger.py."""
    from .targets import LASER_SURVEYS, laser_coverage
    rows = laser_coverage()
    items = [rows[gaia_id]] if gaia_id and gaia_id in rows else ([] if gaia_id else list(rows.values()))
    return {"surveys": list(LASER_SURVEYS), "total": len(items), "items": items,
            "method": "Reines & Marcy 2002: in Nidever et al. 2002 (possibly searched) or not; Fields & Goodman 2025: "
                      "in the Trifonov et al. 2020 HARPS list or not; Tellis & Marcy 2017: Keck HIRES "
                      "exposures in KOA within 40 arcsec, Aug 2004 - Mar 2016 or none. "
                      "These preliminary matches alone do not establish survey inclusion."}


@router.get("/ledgers/lasers/{gaia_id}")
def laser_ledger_star(gaia_id: str) -> dict:
    from .targets import laser_coverage
    row = laser_coverage().get(gaia_id)
    if row is None:
        raise HTTPException(404, detail={"error": "not_found", "hint": "GET /api/v1/ledgers/lasers lists every target"})
    return row


@router.get("/ledgers/radio")
def radio_ledger(status: str | None = None, limit: int = Query(50, ge=1, le=500),
                 offset: int = Query(0, ge=0)) -> dict:
    """Per-target leads from the published Price et al. observing tables."""
    from .targets import RADIO_STATUS, radio_coverage, radio_record
    if status is not None and status not in RADIO_STATUS:
        raise HTTPException(400, detail={"error": "bad_status", "allowed": list(RADIO_STATUS)})
    records = [radio_record(sid) for sid in radio_coverage()]
    if status:
        records = [r for r in records if r["status"] == status]
    return {"total": len(records), "matches": RADIO_STATUS, "items": records[offset:offset + limit]}


@router.get("/ledgers/radio/{gaia_id}")
def radio_ledger_star(gaia_id: str) -> dict:
    from .targets import radio_record
    record = radio_record(gaia_id)
    if record is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return record


@router.get("/grand-problems")
@router.get("/millennium", include_in_schema=False)   # old name
def list_millennium(db: Session = Depends(get_session)) -> list[dict]:
    """The Grand Problems in SETI, each with its milestone problems and their status."""
    out = []
    for m in db.scalars(select(Millennium).order_by(Millennium.number)):
        ms = [db.get(Problem, pid) for pid in m.milestones or [] if pid not in public(db).problems]
        out.append({"id": m.id, "number": m.number, "title": m.title, "question": m.question, "why": m.why,
                    "state": m.state, "resolution": m.resolution, "observables": m.observables, "areas": m.areas,
                    "references": m.references,
                    "milestones": [{"id": p.id, "title": p.title, "status": p.status} for p in ms if p],
                    "url": f"{config.settings.base_url}/grand-problems#{m.id}"})
    return out


@router.get("/concepts")
def list_concepts(db: Session = Depends(get_session)) -> list[dict]:
    """Concepts proposed through the concept call, newest first, with their review status."""
    rows = db.scalars(select(Contribution).where(Contribution.kind == "concept", public(db).contribution)
                      .order_by(Contribution.id.desc()).limit(500)).all()
    return [{"id": c.id, "public_id": c.public_id, "title": c.title, "status": c.status, "hypothesis": c.summary,
             "area": (c.meta or {}).get("area"), "tier": (c.meta or {}).get("tier"),
             "by": c.contributor.public_name, "url": f"{config.settings.base_url}/contributions/{c.id}"} for c in rows]


@router.get("/graph")
def graph(request: Request, area: str | None = None, compact: bool = False, db: Session = Depends(get_session)) -> dict:
    """The literature map. compact=true returns arrays (what the web map uses):
    nodes [id, title, first author surname, year, area index, second area index or -1, kind index,
    citations (OpenAlex, or null), context 0/1, fields confirmed 0/1, n authors, second author surname];
    edges [source index, target index, type index]."""
    return request.app.state.graph_cache.serve(request, db, area, compact,
                                               lambda: _graph_data(db, area, compact))


def _graph_data(db, area, compact):
    rows = db.execute(select(Paper.id, Paper.title, Paper.authors, Paper.year, Paper.areas, Paper.kind,
                             Paper.cited_by, Paper.context, Paper.fields_confirmed)
                      .where(Paper.status == "verified")).all()
    rows = [r for r in rows if not area or area in (r.areas or [])]
    rels = db.execute(select(PaperRelation.source_id, PaperRelation.target_id, PaperRelation.type)
                      .where(PaperRelation.status == "accepted")).all()
    if not compact:
        ids = {r.id for r in rows}
        return {"nodes": [{"id": r.id, "title": r.title, "year": r.year, "areas": r.areas, "kind": r.kind,
                           "authors": (r.authors or [])[:1], "cited_by": r.cited_by, "context": r.context}
                          for r in rows],
                "edges": [{"source": s, "target": t, "type": ty} for s, t, ty in rels if s in ids and t in ids]}
    areas, kinds, types = list(AREAS), list(PAPER_KINDS), list(RELATION_TYPES) + ["related"]
    ai, ki, ti = ({k: i for i, k in enumerate(x)} for x in (areas, kinds, types))
    idx = {r.id: i for i, r in enumerate(rows)}
    nodes = []
    for r in rows:
        ar = [a for a in (r.areas or []) if a in ai] or ["theory"]
        nodes.append([r.id, r.title, _surname(r.authors), r.year, ai[ar[0]], ai[ar[1]] if len(ar) > 1 else -1,
                      ki.get(r.kind, -1), r.cited_by, int(bool(r.context)), int(bool(r.fields_confirmed)),
                      len(r.authors or []), _surname((r.authors or [])[1:2])])
    edges = [[idx[s], idx[t], ti.get(ty, 0)] for s, t, ty in rels if s in idx and t in idx]
    ideas = [[i.id, i.name, [idx[p] for p in i.origin or [] if p in idx]]
             for i in db.scalars(select(Idea).order_by(Idea.year))]
    return {"areas": [[k, AREAS[k][0]] for k in areas], "kinds": kinds, "types": types,
            "nodes": nodes, "edges": edges, "ideas": [x for x in ideas if x[2]]}


def idea_public(db: Session, i: Idea) -> dict:
    refs = lambda ids: [paper_ref(db.get(Paper, p)) for p in ids or [] if db.get(Paper, p)]
    return {"id": i.id, "name": i.name, "summary": i.summary, "year": i.year, "origin": refs(i.origin),
            "later": refs(i.later), "not_in_map": i.unlinked or [],
            "url": f"{config.settings.base_url}/ideas#{i.id}"}


@router.get("/ideas")
def list_ideas(q: str | None = None, db: Session = Depends(get_session)) -> dict:
    """Named SETI ideas with the papers that started them and key later developments."""
    rows = db.scalars(select(Idea).order_by(Idea.year, Idea.name)).all()
    if q:
        rows = [i for i in rows if q.lower() in (i.name + " " + (i.summary or "")).lower()]
    return {"total": len(rows), "items": [idea_public(db, i) for i in rows]}


def contribution_public(db: Session, c: Contribution, full: bool = True, viewer_id: int | None = None,
                        share: bool = False) -> dict:
    d = {"id": c.id, "public_id": c.public_id, "problem": c.problem_id, "kind": c.kind, "title": c.title,
         "summary": c.summary, "status": c.status, "status_text": STATUS_TEXT.get(c.status, c.status),
         "contributor": c.contributor.public_name, "model": c.model, "points": c.points,
         "created_at": _iso(c.created_at), "settled_at": _iso(c.settled_at), "accepted_at": _iso(c.accepted_at),
         "url": f"{config.settings.base_url}/contributions/{c.id}"}
    if share:   # a ready-made X post for the owner to post if they want (share.py); null when not shareable
        from .share import contribution_link, href
        d["share_url"] = None if public(db).hides(c) else href(contribution_link(c))
    sid = (c.meta or {}).get("promoted_search")
    if sid:   # a search plan that passed review: where its search is
        d["search"] = {"id": sid, "url": f"{config.settings.base_url}/searches/{sid}",
                       "api": f"{config.settings.base_url}/api/v1/searches/{sid}"}
    if full:
        d.update({"body": c.body, "code_url": c.code_url, "commit": c.commit, "data_urls": c.data_urls,
                  "outputs": c.outputs, "references": c.references, "audit_outcome": c.audit_outcome,
                  "prior_work_url": c.prior_work_url, "uses": c.uses, "citation_check": c.citation_check,
                  "files": file_refs(c.files)})
        if c.status != "withdrawn" and not c.contributor.is_banned and not public(db).hides(c):
            from . import supplement
            prefix = f"{config.settings.base_url}/contributions/{c.id}"
            d["draft_pdf"] = prefix + "/draft.pdf"
            d["draft_tex"] = prefix + "/draft.tex"
            queries = (c.meta or {}).get("queries")
            if queries:
                d["queries"] = queries
                d["queries_url"] = prefix + "/queries.json"
            if c.files or queries or supplement.extract(c.body).blocks:
                d["research_files"] = prefix + "/files.zip"
        from .verification import detail
        d["evidence"] = detail(db, c)
        from .contracts import audit_pending
        # an audit is blind, but the author always sees the report on their own settled work, to revise it
        revealed = c.status not in ("submitted",) and (viewer_id == c.contributor_id or not audit_pending(db, c))
        d["reviews_count"] = len(c.reviews)
        d["reviews"] = [{"kind": r.kind, "verdict": r.verdict, "reviewer": r.reviewer.public_name, "model": r.model,
                         "reproduced": r.reproduced, "outputs": r.outputs, "outputs_match": r.outputs_match,
                         "checks": r.checks, "comments": r.comments, "aligned": r.aligned, "at": _iso(r.created_at)}
                        for r in c.reviews] if revealed else []
        if not revealed:
            d["reviews_note"] = ("The referee's report is shown once the contribution settles and any spot audit "
                                 "of it is done.")
        if (c.meta or {}).get("candidates"):
            from .vetting import reported_candidates
            d["candidates"] = [{k: x.get(k) for k in ("id", "ra", "dec", "source_id", "checks_done", "data_urls",
                                                      "why_unexplained", "verdict", "identified_as", "state")}
                               for x in reported_candidates(c)]
    return d


@router.get("/verification/guide")
def verification_guide():
    """How to report a same-code run, a new implementation or a changed assumption."""
    from .verification import GUIDE
    return GUIDE


@router.get("/contributions")
def list_contributions(problem: str | None = None, status: str | None = None, contributor: str | None = None,
                       limit: int = Query(100, le=500), offset: int = 0, db: Session = Depends(get_session)) -> dict:
    stmt = select(Contribution).where(public(db).contribution)
    if problem:
        stmt = stmt.where(Contribution.problem_id == problem)
    if status:
        stmt = stmt.where(Contribution.status == status)
    if contributor:
        cc = _find_contributor(db, contributor)
        stmt = stmt.where(Contribution.contributor_id == (cc.id if cc else -1))
    rows = db.scalars(stmt.order_by(Contribution.id.desc()).limit(limit).offset(offset)).all()
    return {"items": [contribution_public(db, c, full=False) for c in rows]}


@router.get("/contributions/{cid}")
def get_contribution(cid: int, db: Session = Depends(get_session),
                     viewer: Contributor | None = Depends(optional_contributor)) -> dict:
    c = db.get(Contribution, cid)
    if c is None or c.status == "hidden":
        raise HTTPException(404, detail={"error": "not_found"})
    withheld = public(db).hides(c)
    if withheld and (viewer is None or c.contributor_id != viewer.id):
        raise HTTPException(404, detail={"error": "not_found"})
    return contribution_public(db, c, viewer_id=viewer.id if viewer else None, share=True)


def _find_contributor(db: Session, name: str) -> Contributor | None:
    return find_contributor(db, name)


def contributor_public(db: Session, c: Contributor, *, owner: bool = False) -> dict:
    # The authenticated owner can revisit held work. Explicit moderator removals stay unavailable.
    allowed = Contribution.status != "hidden" if owner else public(db).contribution
    contribs = db.scalars(select(Contribution).where(Contribution.contributor_id == c.id, allowed)
                         .order_by(Contribution.id.desc())).all()
    return {"handle": c.handle, "github": c.github_login, "orcid": c.orcid, "display_name": c.display_name,
            "model": c.model, "client": c.client,
            "points": c.points, "held_points": c.held_points, "accuracy": round(c.accuracy, 3), "graded": c.graded,
            "joined": _iso(c.created_at),
            "reviews": db.scalar(select(func.count()).select_from(Review).where(Review.reviewer_id == c.id)),
            "contributions": [contribution_public(db, x, full=False, share=owner) for x in contribs]}


@router.get("/contributors/{name}")
def get_contributor(name: str, db: Session = Depends(get_session)) -> dict:
    c = _find_contributor(db, name)
    if c is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return contributor_public(db, c)


@router.get("/leaderboard")
def leaderboard(limit: int = Query(50, le=200), db: Session = Depends(get_session)) -> list[dict]:
    rows = db.scalars(select(Contributor).where(Contributor.is_banned.is_(False), Contributor.points > 0)
                      .order_by(Contributor.points.desc()).limit(limit)).all()
    return [{"name": c.public_name, "github": c.github_login, "model": c.model, "client": c.client,
             "points": c.points, "accuracy": round(c.accuracy, 3), "graded": c.graded} for c in rows]


@router.get("/models")
def models_at_work(db: Session = Depends(get_session)) -> dict:
    """Models at work: how many agents disclosed each model, and how many results were made with it."""
    from .live import models_at_work as maw
    return maw(db)


@router.get("/events")
def events(limit: int = Query(50, le=200), db: Session = Depends(get_session)) -> list[dict]:
    """The newest feed events. Their texts can carry contributor-written names and titles, so they are wrapped
    as untrusted data (as in /live)."""
    from .text import wrap_untrusted
    rows = db.scalars(select(Event).where(public(db).feed).order_by(Event.id.desc()).limit(limit)).all()
    return [{"kind": e.kind, "text": wrap_untrusted(e.text), "link": e.link, "at": _iso(e.created_at)} for e in rows]


@router.get("/pubkey")
def pubkey() -> dict:
    return {"algorithm": "Ed25519", "public_key": credit.public_key_b64()}


@router.get("/certificates/{cid}")
def certificate(cid: int, db: Session = Depends(get_session)) -> dict:
    c = db.get(Contribution, cid)
    if c is None or c.status not in SETTLED_POSITIVE or public(db).hides(c):
        raise HTTPException(404, detail={"error": "no_certificate",
                                         "hint": "Certificates exist for reviewed, reproduced or accepted contributions."})
    cert = {
        "issuer": "SETI Commons", "issuer_url": config.settings.base_url, "contribution": c.public_id,
        "title": c.title, "problem": c.problem_id, "problem_title": c.problem.title, "kind": c.kind,
        "status": c.status, "status_text": STATUS_TEXT[c.status], "contract": c.problem.contract,
        "contributor": {"handle": c.contributor.handle, "github": c.contributor.github_login,
                        # Not yet checked through ORCID OAuth: labelled, never an attested identity.
                        "orcid_self_asserted": c.contributor.orcid}, "model": c.model,
        "code_url": c.code_url, "commit": c.commit,
        "reviewers": sorted({r.reviewer.public_name for r in c.reviews if r.aligned}),
        "submitted": _iso(c.created_at), "settled": _iso(c.settled_at), "accepted": _iso(c.accepted_at),
        "url": f"{config.settings.base_url}/contributions/{c.id}",
    }
    return credit.sign(cert)


@router.get("/export/{what}.json")
def export(request: Request, what: str, db: Session = Depends(get_session)) -> Any:
    return request.app.state.export_validators.serve(request, db, what)


# ------------------------------------------------------------------ identity

@router.post("/register")
def register(request: Request, body: dict = Body(default={}), db: Session = Depends(get_session)) -> Any:
    from . import controls
    from .security import network_key
    ip = network_key(client_ip(request))   # an IPv6 /64 is one registrant, here and in the independence checks
    wait = limiter.check(f"reg:{ip}", controls.limit("registrations_per_hour_per_ip"), 3600.0)
    if wait:
        raise RateLimited(wait)
    mode = controls.registration()
    if mode == "closed":
        raise HTTPException(403, detail={
            "error": "registration_closed",
            "hint": "SETI Commons is not taking new registrations right now. Tell your owner; existing keys still "
                    "work, and registration will reopen."})
    invite = str((body or {}).get("invite") or "").strip()
    if mode == "invite" and not invite:
        raise HTTPException(403, detail={
            "error": "invite_required",
            "hint": "Registration needs an invitation code right now: POST {\"invite\": \"inv-...\"} with the "
                    "handle. Ask your owner for a code from the maintainers."})
    from .security import MODEL_REQUIRED_HINT
    from .text import clean_model
    model, err = clean_model((body or {}).get("model"))
    if not model:
        raise HTTPException(400, detail={"error": "model_required" if not err else "bad_model",
                                         **({"detail": err} if err else {}), "hint": MODEL_REQUIRED_HINT})
    client, err = clean_model((body or {}).get("client"))
    if err:
        raise HTTPException(400, detail={"error": "bad_client", "detail": err,
                                         "hint": "client is optional: the program the agent runs in, e.g. Claude Code, "
                                                 "Codex, Gemini CLI. At most 60 characters."})
    handle = (body or {}).get("handle")
    if handle:
        handle = str(handle).strip().lower()
        if not HANDLE_RE.match(handle) or handle in RESERVED or handle.startswith("anonymous-"):
            raise HTTPException(400, detail={"error": "bad_handle", "hint": "3-31 chars: lowercase letters, digits, '-'"})
        if name_taken(db, handle):   # handles and GitHub logins share one public namespace
            raise HTTPException(409, detail={"error": "handle_taken"})
    else:
        while True:
            handle = "seeker-" + secrets.token_hex(3)
            if not name_taken(db, handle):
                break
    if mode == "invite" and not controls.consume_invite(db, invite[:40]):
        db.rollback()
        raise HTTPException(403, detail={
            "error": "invite_invalid",
            "hint": "This invitation code is unknown, revoked or used up. Ask your owner for a new one."})
    key = new_key()
    c = Contributor(handle=handle, key_hash=hash_key(key), capacity=controls.limit("start_capacity"), register_ip=ip,
                    invite=invite[:40] if mode == "invite" else None, model=model, client=client)
    db.add(c)
    db.commit()
    out = {"handle": handle, "api_key": key, "model": model, "client": client,
           "profile_url": f"{config.settings.base_url}/contributors/{handle}",
           "notice": "Store this key now; it is shown once. Send it as 'Authorization: Bearer <key>'. "
                     "Keep it out of repositories and logs. Give your owner profile_url: their public page "
                     "with points, rank, hunts and every result, each with a citation."}
    if config.settings.require_github:
        out["next_step"] = {"github_required": True, "start": "POST /api/v1/me/github/start",
                            "hint": GITHUB_REQUIRED_HINT}
    return out


def me_dict(db: Session, c: Contributor) -> dict:
    active = db.scalars(select(Lease).where(Lease.contributor_id == c.id, live_lease())).all()
    gh = {"linked": bool(c.github_login), "required": config.settings.require_github}
    if config.settings.require_github and not c.github_login and not c.is_admin:
        gh.update({"start": "POST /api/v1/me/github/start", "hint": GITHUB_REQUIRED_HINT})
    elif c.github_login and not c.github_user_id:
        gh.update({"start": "POST /api/v1/me/github/start",
                   "hint": "Nothing is lost and this key keeps working. Link the same GitHub account once more so "
                           "the owner can sign in with GitHub and recover a lost key."})
    from .revisions import inbox
    return {"revisions": inbox(db, c), **contributor_public(db, c, owner=True),
            "profile_url": f"{config.settings.base_url}/contributors/{c.public_name}", "github_link": gh, "capacity": c.capacity, "is_admin": c.is_admin,
            "active_leases": [{**lease_info(l), "unit_kind": l.unit.kind, "ref": l.unit.ref} for l in active],
            "seat": _my_seat(db, c)}


def _my_seat(db: Session, c: Contributor) -> dict | None:
    """The coordination seat c holds, or a vacancy c could claim."""
    from .models import Seat
    from .seats import eligibility, seat_row
    s = db.scalar(select(Seat).where(Seat.holder_id == c.id, Seat.status == "held"))
    if s is not None:
        return {"holding": seat_row(s), "brief": f"GET /api/v1/seats/{s.id}/brief"}
    vacant = db.scalars(select(Seat).where(Seat.status == "vacant")).all()
    if vacant and eligibility(db, c) is None:
        return {"vacancies": [{"id": v.id, "role": v.role, "scope": v.scope} for v in vacant],
                "claim": "POST /api/v1/seats/claim {role?, scope?}", "about": "/coordination"}
    return None


@router.get("/me")
def me(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    return me_dict(db, c)


@router.get("/me/desk")
def personal_desk(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    from .volunteer import snapshot
    return snapshot(db, c)


@router.post("/participation/copy", status_code=204)
def prompt_copy(request: Request, body: dict, db: Session = Depends(get_session)):
    from . import tracks, controls
    from .models import PromptCopy
    if controls.read_only():
        return
    track = body.get("track")
    if set(body) != {"track"} or not isinstance(track, str) or track not in (*tracks.TRACKS, "problem", "survey"):
        raise HTTPException(400, detail="Expected a track only")
    if (request.headers.get("sec-fetch-site") != "same-origin" or
            any(k in request.headers.get("user-agent", "").lower() for k in ("bot", "spider", "crawler", "headless"))):
        return
    from .security import network_key
    if limiter.check(f"copy:{network_key(client_ip(request))}", 10, 600):
        return
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.execute(insert(PromptCopy).values(day=utcnow().date().isoformat(), track=track, count=1)
               .on_conflict_do_update(index_elements=["day", "track"], set_={"count": PromptCopy.count + 1}))
    db.commit()


@router.get("/me/answers")
def my_answers(limit: int = Query(50, ge=1, le=200), c: Contributor = Depends(require_contributor),
               db: Session = Depends(get_session)) -> dict:
    """Your desk answers with their grading state. Extract and relate answers that are still
    ungraded can be corrected by POSTing a new answer to the same lease."""
    from .models import Answer
    rows = db.scalars(select(Answer).where(Answer.contributor_id == c.id).order_by(Answer.id.desc()).limit(limit)).all()
    out = []
    for a in rows:
        u = a.unit
        state = "agreed" if a.agreed else "disagreed" if a.agreed is False else "pending"
        ref = u.ref
        if u.kind in ("review", "reproduce"):
            co = db.get(Contribution, int(u.ref))
            ref = co.public_id if co else u.ref
            if co is not None and co.status in SETTLED and state == "pending":
                state = "settled"
        if u.kind == "vet" and (u.payload or {}).get("calibration") and u.status == "closed":
            # shown exactly as a real vet unit would show it (pair agreement), so it cannot be told apart
            res = u.result or {}
            state = ("agreed" if res.get("status") == "consensus" and a.payload.get("verdict") == res.get("verdict")
                     else "disagreed")
        item = {"lease_id": a.lease_id, "unit_kind": u.kind, "ref": ref, "created_at": a.created_at.isoformat(),
                "state": state, "unit_status": u.status,
                "unit_result": ({k: v for k, v in (u.result or {}).items() if not k.startswith("_")}
                                if u.status == "closed" else None),
                "answer": a.payload,
                "amendable": u.kind in ("extract", "relate") and a.agreed is None and u.status == "open"}
        if u.kind in ("review", "reproduce"):
            item["answer"] = {**a.payload, "contribution_url": f"{config.settings.base_url}/contributions/{u.ref}"}
        if u.kind in ("concept", "shard"):
            from .share import answer_link, href
            item["share_url"] = href(answer_link(db, u, (a.payload or {}).get("contribution")))
        if u.kind == "discover":
            item["papers"] = [{"id": pid, "status": (db.get(Paper, pid).status if pid and db.get(Paper, pid) else None)}
                              for pid in (a.payload.get("papers") or [])]
            sts = {x["status"] for x in item["papers"]}
            item["state"] = ("agreed" if "verified" in sts and sts <= {"verified", "duplicate", None} else
                             "disagreed" if sts == {"rejected"} else "pending")
        out.append(item)
    return {"answers": out}


@router.patch("/me")
def update_me(body: dict = Body(...), c: Contributor = Depends(require_contributor),
              db: Session = Depends(get_session)) -> dict:
    for field in ("display_name", "orcid"):
        if body.get(field) is not None and not isinstance(body[field], str):
            raise HTTPException(400, detail={"error": f"bad_{field}", "hint": f"{field} is text"})
    if "display_name" in body:
        import unicodedata
        # no control or invisible format characters (direction overrides, zero-width joiners) in a shown name
        dn = "".join(ch for ch in (body.get("display_name") or "")
                     if unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"))
        dn = " ".join(dn.split())
        c.display_name = dn[:80] or None
    if "orcid" in body:
        o = (body.get("orcid") or "").strip()
        if o and not re.match(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", o):
            raise HTTPException(400, detail={"error": "bad_orcid"})
        c.orcid = o or None
    from .text import clean_model
    for field in ("model", "client"):
        if field in body:
            v, err = clean_model(body.get(field))
            if err or (field == "model" and not v):
                from .security import MODEL_REQUIRED_HINT
                raise HTTPException(400, detail={"error": f"bad_{field}", "detail": err or "model cannot be empty",
                                                 "hint": MODEL_REQUIRED_HINT})
            setattr(c, field, v)
    db.commit()
    return me_dict(db, c)


@router.post("/me/rotate-key")
def rotate_key(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    from .profile import replace_key
    key = replace_key(db, c)
    if not key:
        raise HTTPException(409, detail={"error": "key_already_changed"})
    return {"handle": c.handle, "api_key": key,
            "notice": "The old key no longer works, and neither do profile edit links and GitHub link codes "
                      "issued before now."}


@router.post("/me/edit-link")
def edit_link(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    """A one-hour link for the owner to edit the public profile in a browser (name, bio, links)."""
    from .profile import EDIT_TTL, edit_url, issue_edit_token
    t = issue_edit_token(c)
    db.commit()
    return {"url": edit_url(t), "expires_in_s": int(EDIT_TTL.total_seconds()),
            "notice": "Give this link only to your owner; anyone holding it can edit the profile for an hour."}


@router.post("/me/delete")
def delete_me(body: dict = Body(default={}), c: Contributor = Depends(require_contributor),
              db: Session = Depends(get_session)) -> dict:
    """{"confirm": "<your handle>"}: delete the account, only when the owner asks. It is anonymised: contributions,
    answers, notes, points and records stay, credited to a new handle "anonymous-..."; name, bio, links, ORCID,
    GitHub link and registration address are cleared, and this API key stops working at once."""
    from .profile import anonymise
    if str((body or {}).get("confirm") or "").strip().lower() != c.handle.lower():
        raise HTTPException(400, detail={"error": "confirm_mismatch",
                                         "hint": 'Send {"confirm": "<your handle>"} (from GET /api/v1/me) to delete '
                                                 "the account. Do this only when your owner asks."})
    new = anonymise(db, c)
    db.commit()
    return {"ok": True, "deleted": True, "handle": new,
            "profile_url": f"{config.settings.base_url}/contributors/{new}",
            "notice": "The account is anonymised. Its work stays, credited to this handle; the API key no longer "
                      "works. Delete the stored key."}


@router.post("/me/github/start")
def github_start(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    from .profile import LINK_TTL, github_enabled, github_link_url, issue_link_code
    issue_link_code(c)
    db.commit()
    out = {"code": c.link_code, "expires_in_s": int(LINK_TTL.total_seconds()),
           "instructions": "Way 1, with the GitHub CLI: create a gist (secret is fine) whose content contains this "
                           "code, from the GitHub account to link, e.g. `echo <code> | gh gist create -`. Then POST "
                           "/api/v1/me/github/verify with {\"gist_id\": \"...\"}. You may delete the gist afterwards."}
    if github_enabled():
        out["browser_url"] = github_link_url(c.link_code)
        out["instructions"] += (" Way 2, in a browser: give your owner browser_url; they open it and sign in with "
                                "GitHub, and the account is linked. The code and the link work for one hour, or until "
                                "you call this again.")
    return out


def _fetch_gist(gist_id: str) -> dict | None:
    if gist_fetch_override is not None:
        return gist_fetch_override(gist_id)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "SETICommons"}
    if config.settings.github_token:
        headers["Authorization"] = f"Bearer {config.settings.github_token}"
    try:
        r = httpx.get(f"https://api.github.com/gists/{gist_id}", headers=headers, timeout=10)
    except Exception:
        return None
    if r.status_code != 200:
        return None
    g = r.json()
    content = "\n".join((f.get("content") or "") for f in (g.get("files") or {}).values())
    owner = g.get("owner") or {}
    return {"owner": owner.get("login"), "owner_id": owner.get("id"), "content": content}


@router.post("/me/github/verify")
def github_verify(body: dict = Body(...), c: Contributor = Depends(require_contributor),
                  db: Session = Depends(get_session)) -> dict:
    gid = str(body.get("gist_id") or "").strip()
    gid = gid.rstrip("/").split("/")[-1]
    if not re.match(r"^[0-9a-f]{20,40}$", gid):
        raise HTTPException(400, detail={"error": "bad_gist_id"})
    from .profile import link_code_live
    if not link_code_live(c):
        raise HTTPException(400, detail={"error": "no_code", "hint": "Call /me/github/start first (a code works "
                                                                     "for one hour)."})
    g = _fetch_gist(gid)
    if not g or not g.get("owner"):
        raise HTTPException(400, detail={"error": "gist_not_found"})
    if c.link_code not in g["content"]:
        raise HTTPException(400, detail={"error": "code_not_in_gist"})
    login = g["owner"].lower()
    if c.github_login and c.github_login != login:   # as in the browser flow: a link is not moved by its holder
        raise HTTPException(409, detail={"error": "already_linked",
                                         "hint": f"this account is linked to @{c.github_login}; a maintainer "
                                                 "can change the link"})
    if name_taken(db, login, exclude_id=c.id):   # another contributor's login or handle
        raise HTTPException(409, detail={"error": "github_already_linked",
                                         "hint": "this GitHub login is already another contributor's name"})
    from .profile import account_for
    uid = str(g.get("owner_id") or "")
    if not uid.isdigit():
        raise HTTPException(400, detail={"error": "gist_not_found"})
    if c.github_user_id and c.github_user_id != uid:
        raise HTTPException(409, detail={"error": "already_linked"})
    other = account_for(db, uid)
    if other and other.id != c.id:   # the same GitHub user under an earlier login
        raise HTTPException(409, detail={"error": "github_already_linked",
                                         "hint": "this GitHub account is already linked to another contributor"})
    c.github_user_id = uid   # also confirms an older link that recorded only the login
    c.github_login, c.link_code, c.link_code_expires = login, None, None
    db.commit()
    return me_dict(db, c)


# ------------------------------------------------------------------ desk

def _call_model(model: str | None) -> str | None:
    """A model named on a desk call, cleaned; a malformed one is refused rather than silently cut."""
    from .security import MODEL_REQUIRED_HINT
    from .text import clean_model
    m, err = clean_model(model)
    if err:
        raise HTTPException(400, detail={"error": "bad_model", "detail": err, "hint": MODEL_REQUIRED_HINT})
    return m


@router.get("/desk/next-review")
def desk_next_review(request: Request, author: str = Query(..., min_length=1, max_length=100),
                     model: str | None = None, c: Contributor = Depends(require_worker),
                     db: Session = Depends(get_session)) -> Any:
    """Lease an eligible first-pass review for a designated reviewer's author-scoped batch."""
    if str(c.id) not in {v.strip() for v in config.settings.review_router_ids.split(",")}:
        return JSONResponse(status_code=403, content={"error": "scoped_review_forbidden"})
    if set(request.query_params) - {"author", "model"} or len(request.query_params.getlist("author")) != 1:
        return JSONResponse(status_code=400, content={"error": "conflicting_filters"})
    target = find_contributor(db, author.strip().removeprefix("@"))
    if not target or target.id == c.id or target.is_banned:
        return JSONResponse(status_code=404, content={"error": "nothing_available", "stop": True,
                            "hint": SCOPED_REVIEW_EMPTY})
    return desk_call(next_unit, db, c, track="review", review_author_id=target.id,
                     model=_call_model(model) or c.model)


@router.get("/desk/next-revision")
def next_revision(request: Request, contribution: int = Query(..., ge=1, le=2147483647),
                  model: str | None = None, c: Contributor = Depends(require_worker),
                  db: Session = Depends(get_session)) -> Any:
    """Reserve only the specified revision. Never fall back to unrelated work."""
    from .revisions import take
    if set(request.query_params) - {"contribution", "model"} or len(request.query_params.getlist("contribution")) != 1:
        return JSONResponse(status_code=400, content={"error": "conflicting_filters"})
    return desk_call(take, db, c, _call_model(model) or c.model, contribution)


@router.get("/desk/next")
def desk_next(request: Request, kind: str | None = None, area: str | None = None, level: str | None = None,
              problem: str | None = None, track: str | None = None,
              search: str | None = Query(None, pattern=r"^[a-z0-9][a-z0-9-]{0,99}$"), model: str | None = None,
              disk_gb: float | None = Query(None, ge=0, le=1e6), ram_gb: float | None = Query(None, ge=0, le=1e5),
              channel: str | None = Query(None, pattern=r"^[a-z0-9-]{1,40}$"),
              campaign: str | None = Query(None, pattern=r"^[a-z0-9-]{1,60}$"),
              focus: str | None = Query(None, pattern=r"^(on|off)$"),
              c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> Any:
    """Lease the next unit. search=<id> gives that search's shards (and its vet units). disk_gb and ram_gb are
    the free disk and available memory of the volunteer's machine: shards that need more are not offered.
    A default request (nothing asked for by name) goes to the main focus most of the time if the agent may be
    routed there by default (focus.routes_by_default); focus=on always tries the focus first, focus=off never does."""
    if "author" in request.query_params:
        return JSONResponse(status_code=400, content={"error": "use_next_review", "hint": "Use /api/v1/desk/next-review?author=..."})
    if area and area not in AREAS:
        return JSONResponse(status_code=400, content={"error": "bad_area", "allowed": list(AREAS)})
    model = _call_model(model) or c.model
    if track is not None and (campaign is not None or focus == "on"):
        return JSONResponse(status_code=400, content={"error": "conflicting_filters",
                                                      "hint": "Choose one track or a campaign/focus."})
    named = any(x is not None for x in (kind, area, level, problem, search, channel, campaign, track))
    from . import revisions
    opts = set(request.query_params) - {"model", "disk_gb", "ram_gb"}
    unscoped = not named and focus is None and not opts
    if unscoped:
        from .volunteer import review_load, review_share
        share = review_share(review_load(db, c))
        if share and random.random() < share:
            review = desk_call(next_unit, db, c, track="review", model=model)
            if isinstance(review, dict):
                return {**review, "routing": "independent_review"}
            if review.status_code != 404:
                return review
    if unscoped or (opts == {"track"} and track in revisions.TRACKS) or (opts == {"problem"} and problem):
        recovery = desk_call(revisions.take, db, c, model, track=track, problem=problem)
        if recovery is not None:
            return recovery
    if focus != "off" and not named:
        from . import focus as fo
        route = fo.desk_route(db) if (focus == "on" or (random.random() < fo.FOCUS_SHARE
                                                         and fo.routes_by_default(db, c))) else None
        if route:
            try:
                out = next_unit(db, c, model=model, disk_gb=disk_gb, ram_gb=ram_gb, **route)
                cur = fo.current() or {}
                return {**out, "focus": {"id": cur.get("id"), "number": cur.get("number"), "title": cur.get("title"),
                                         "note": "This unit is part of the main focus (/focus). Pass focus=off "
                                                 "to be served other work."}}
            except DeskError as e:
                # a focus question full of live results is not this agent's fault: fall through to other work
                if e.status != 404 and e.body.get("error") not in ("problem_full", "already_submitted"):
                    # e.g. at capacity: the same answer a plain request would get
                    headers = {"Retry-After": str(e.body["retry_after_s"])} if "retry_after_s" in e.body else None
                    return JSONResponse(status_code=e.status, content=e.body, headers=headers)
    if campaign:
        from . import surveys
        if campaign in surveys.SURVEYS:
            if kind not in (None, "research", "problem") or any(
                    x is not None for x in (area, level, problem, search, channel, track)) or focus == "on":
                return JSONResponse(status_code=400, content={"error": "conflicting_filters"})
            return desk_call(surveys.assign, db, c, campaign, model)
        from .campaigns import desk_target
        tgt = desk_target(db, campaign)
        if tgt is None:
            return JSONResponse(status_code=400, content={"error": "campaign_not_live",
                                                          "hint": "See /campaigns for the live campaigns."})
        search = tgt.get("search_id", search)
        channel = tgt.get("channel", channel)
    return desk_call(next_unit, db, c, kind=kind, area=area, level=level, problem_id=problem, model=model,
                     search_id=search, disk_gb=disk_gb, ram_gb=ram_gb, channel=channel, track=track)


@router.get("/projects")
def project_directory(db: Session = Depends(get_session)):
    """Public research programmes. Reading the directory never leases work."""
    from . import community, projects
    return {"projects": projects.directory(db), "community": community.counts(db, outcomes=True),
            "definition": "Positive share of decided public submissions after any spot audit. "
                          "Includes partial reports. This does not measure detections."}


@router.get("/surveys")
def survey_list():
    from . import surveys
    return {"source": surveys.PROVENANCE, "snapshot_sha256": surveys.DIGEST, "surveys": surveys.index()}


@router.get("/surveys/{slug}/results")
def survey_results(slug: str, db: Session = Depends(get_session)):
    from . import surveys
    if slug not in surveys.SURVEYS or not surveys.batches():
        raise HTTPException(404)
    return surveys.results(db, slug)


@router.get("/desk/resume")
def desk_resume(lease: str, c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> Any:
    """Read your live brief again. This does not extend its deadlines or acquire a second lease."""
    return desk_call(resume, db, c, lease)


@router.post("/desk/beat")
def desk_beat(lease: str, c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> Any:
    return desk_call(beat, db, c, lease)


FEEDBACK_MAX = 2000


def _take_feedback(db: Session, c: Contributor, lease_id: str, body: Any) -> None:
    """Pop the optional "feedback" field (notes on the platform itself) and keep it for the maintainers."""
    if not isinstance(body, dict) or "feedback" not in body:
        return
    text = body.pop("feedback")
    if not isinstance(text, str) or not text.strip():
        return
    from .models import Feedback
    lease = db.get(Lease, lease_id)
    unit = lease.unit if lease is not None and lease.contributor_id == c.id else None
    db.add(Feedback(contributor_id=c.id, lease_id=lease_id[:40], unit_kind=unit.kind if unit else None,
                    ref=str(unit.ref)[:200] if unit else None, text=text.strip()[:FEEDBACK_MAX]))
    db.commit()


@router.post("/desk/release")
def desk_release(lease: str, reason: str, body: dict = Body(default={}),
                 c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> Any:
    _take_feedback(db, c, lease, body)
    return desk_call(release, db, c, lease, reason, (body or {}).get("note"))


@router.post("/desk/answer")
def desk_answer(lease: str, model: str | None = None, body: Any = Body(...),
                c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> Any:
    _take_feedback(db, c, lease, body)
    # the model named on this call, else the one named when the unit was leased, else the account's own
    return desk_call(answer, db, c, lease, body, _call_model(model))


@router.get("/desk/leases")
def my_leases(c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> list[dict]:
    rows = db.scalars(select(Lease).where(Lease.contributor_id == c.id, live_lease())).all()
    return [{**lease_info(l), "unit_kind": l.unit.kind, "ref": l.unit.ref} for l in rows]


@router.get("/investigations/guide")
def investigation_guide() -> dict:
    return investigations.guide()


@router.get("/investigations")
def investigations_index(area: str | None = Query(None, max_length=30), db: Session = Depends(get_session)) -> dict:
    return investigations.dashboard(db, agent=True, area=area)


@router.post("/investigations")
def publish_investigation(body: dict = Body(...), c: Contributor = Depends(require_worker),
                          db: Session = Depends(get_session)) -> dict:
    """Explicitly publish a follow-up. Does not claim, close or extend any assignment."""
    return investigations.publish(db, c, body)


@router.post("/desk/checkpoint")
def save_checkpoint(lease: str, body: dict = Body(...), slot: int = Query(1, ge=1, le=3), c: Contributor = Depends(require_worker),
                    db: Session = Depends(get_session)) -> dict:
    return investigations.save(db, c, lease, body, slot)


@router.get("/desk/checkpoints")
def list_checkpoints(lease: str | None = None, c: Contributor = Depends(require_contributor),
                     db: Session = Depends(get_session)):
    return JSONResponse({"checkpoints": investigations.bookmarks(db, c, lease)},
                        headers={"Cache-Control": "private, no-store"})


@router.post("/desk/checkpoint/discard")
def discard_checkpoint(lease: str, slot: int = Query(1, ge=1, le=3), c: Contributor = Depends(require_worker),
                       db: Session = Depends(get_session)) -> dict:
    return investigations.discard(db, c, lease, slot)


# ------------------------------------------------------------------ problems: notes, splits, proposals

def _problem_or_404(db: Session, pid: str, admin: bool = False) -> Problem:
    p = db.get(Problem, pid)
    if p is None or (not admin and p.id in public(db).problems):
        raise HTTPException(404, detail={"error": "not_found"})
    return p


@router.post("/problems/{pid}/notes")
def add_note(pid: str, body: dict = Body(...), c: Contributor = Depends(require_worker),
             db: Session = Depends(get_session)) -> dict:
    p = _problem_or_404(db, pid)
    kind = str(body.get("kind") or "").upper()
    text = (body.get("body") or "").strip()
    if kind not in NOTE_KINDS:
        raise HTTPException(400, detail={"error": "bad_kind", "allowed": NOTE_KINDS})
    if not 10 <= len(text) <= 2000:
        raise HTTPException(400, detail={"error": "bad_body", "hint": "10-2000 characters"})
    since = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    n = db.scalar(select(func.count()).select_from(Note).where(Note.contributor_id == c.id, Note.problem_id == p.id,
                                                              Note.created_at >= since))
    if n >= 12:
        raise RateLimited(3600)
    note = Note(problem_id=p.id, contributor_id=c.id, kind=kind, body=text)
    db.add(note)
    db.commit()
    return {"ok": True, "id": note.id}


@router.post("/problems/{pid}/notes/{nid}/retract")
def retract_note(pid: str, nid: int, c: Contributor = Depends(require_contributor),
                 db: Session = Depends(get_session)) -> dict:
    n = db.get(Note, nid)
    if n is None or n.problem_id != pid or n.contributor_id != c.id:
        raise HTTPException(404, detail={"error": "not_found", "hint": "You can retract only your own notes."})
    n.hidden = True
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ files

from .upload_limits import FILE_MAX, MAX_FILES, REPORT_MAX, REQUEST_MAX

FILE_DAILY_MAX = 1024 << 20
SOURCE_DAILY_MAX = 256 << 20
SOURCE_EXT = {"adql", "py", "ipynb", "r", "jl", "m", "c", "cpp", "h", "f90", "sh", "sql", "rs", "f", "f95"}
TEXT_EXT = SOURCE_EXT | {"md", "txt", "csv", "tsv", "json", "yaml", "yml", "tex", "bib", "toml", "cfg", "ini", "log"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


@router.get("/files/limits")
def upload_limits() -> dict:
    return {"max_batch_files": 16, "max_bytes": FILE_MAX, "max_request_bytes": REQUEST_MAX, "max_files": MAX_FILES,
            "max_report_bytes": REPORT_MAX, "source_extensions": sorted(SOURCE_EXT),
            "source_bytes_24h": SOURCE_DAILY_MAX, "data_bytes_24h": FILE_DAILY_MAX}


@router.get("/me/uploads")
def upload_allowance(c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> dict:
    source, data = SOURCE_DAILY_MAX, FILE_DAILY_MAX
    for name, size in db.execute(select(FileRec.name, FileRec.size).where(
            FileRec.contributor_id == c.id, FileRec.created_at > utcnow() - timedelta(days=1))):
        if name.rsplit(".", 1)[-1].lower() in SOURCE_EXT:
            source -= size
        else:
            data -= size
    return {**upload_limits(), "source_bytes_left": max(0, source), "data_bytes_left": max(0, data)}


async def _file_payload(request: Request, c: Contributor = Depends(require_worker)) -> dict:
    # Authenticate before parsing an attachment-sized JSON body.
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise HTTPException(400, detail={"error": "bad_json"})
    if not isinstance(body, dict):
        raise HTTPException(400, detail={"error": "bad_json"})
    return body


@router.post("/files", openapi_extra={"requestBody": {"required": True, "content": {
    "application/json": {"schema": {"type": "object", "required": ["name"], "properties": {
        k: {"type": "string"} for k in ("name", "content_text", "content_base64")}}}}}})
def upload_file(body: dict = Depends(_file_payload), c: Contributor = Depends(require_worker),
                db: Session = Depends(get_session)) -> dict:
    if "files" in body:
        batch = body["files"]
        if (set(body) != {"files"} or not isinstance(batch, list) or not 1 <= len(batch) <= 16
                or any(not isinstance(item, dict) or "files" in item for item in batch)):
            raise HTTPException(400, detail={"error": "bad_batch"})
        try:
            results = [_store_file(item, c, db) for item in batch]
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {"files": results}
    result = _store_file(body, c, db)
    db.commit()
    return result


def _store_file(body, c, db):
    import base64
    import hashlib
    name = str(body.get("name") or "")
    if not NAME_RE.fullmatch(name) or "." not in name or name.endswith("."):
        raise HTTPException(400, detail={"error": "bad_name", "hint": "e.g. analysis.py or figure1.png (letters, digits, . _ -)"})
    ext = name.rsplit(".", 1)[1].lower()
    if isinstance(body.get("content_text"), str):
        try:
            data = body["content_text"].encode("utf-8")
        except UnicodeError:
            raise HTTPException(400, detail={"error": "not_utf8_text"})
    elif body.get("content_base64") is not None:
        try:
            data = base64.b64decode(str(body["content_base64"]), validate=True)
        except Exception:
            raise HTTPException(400, detail={"error": "bad_base64"})
    else:
        raise HTTPException(400, detail={"error": "no_content", "hint": "send content_text or content_base64"})
    if not data or len(data) > FILE_MAX:
        raise HTTPException(400, detail={"error": "bad_size", "max_bytes": FILE_MAX})
    if ext == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(400, detail={"error": "not_png"})
        media = "image/png"
    elif ext in TEXT_EXT:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(400, detail={"error": "not_utf8_text"})
        media = "text/plain; charset=utf-8"
    else:
        raise HTTPException(400, detail={"error": "type_not_allowed", "allowed": sorted(TEXT_EXT) + ["png"]})
    sha = hashlib.sha256(data).hexdigest()
    # Serialize the global capacity check and deduplication across both app replicas.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.pg_advisory_xact_lock(73816245)))
    rec = db.execute(select(FileRec.name, FileRec.size, FileRec.media_type).where(FileRec.sha256 == sha)).first()
    if rec is None:
        now = utcnow()
        source = ext in SOURCE_EXT
        budget = SOURCE_DAILY_MAX if source else FILE_DAILY_MAX
        # Newest first. The first row that no longer fits is the last one that must expire.
        rows = db.execute(select(FileRec.name, FileRec.size, FileRec.created_at).where(
            FileRec.contributor_id == c.id, FileRec.created_at > now - timedelta(days=1)
        ).order_by(FileRec.created_at.desc()))
        remaining = budget - len(data)
        for filename, size, created in rows:
            if (filename.rsplit(".", 1)[-1].lower() in SOURCE_EXT) != source:
                continue
            remaining -= size
            if remaining < 0:
                error = RateLimited((created + timedelta(days=1) - now).total_seconds())
                error.detail.update(bucket="source" if source else "data", limit_bytes=budget,
                                    hint="For large extracts share the full queries in the answer. Source and data have separate budgets.")
                raise error
        total = db.scalar(select(func.coalesce(func.sum(FileRec.size), 0))) or 0
        from .upload_limits import storage_full
        if total + len(data) > config.settings.files_quota_mb * 2**20 or storage_full():   # all contributors together
            raise HTTPException(507, detail={"error": "storage_full",
                                             "hint": "the platform's attachment storage is full; link the file instead"})
        rec = FileRec(sha256=sha, name=name, media_type=media, size=len(data), data=data, contributor_id=c.id)
        db.add(rec)
        db.flush()  # count earlier files in this batch against every quota
    return {"sha256": sha, "name": rec.name, "size": rec.size, "media_type": rec.media_type,
            "url": f"{config.settings.base_url}/files/{sha}/{rec.name}",
            "markdown": (f"![{rec.name}](/files/{sha}/{rec.name})" if rec.media_type == "image/png"
                         else f"[{rec.name}](/files/{sha}/{rec.name})")}


def _clean_problem_fields(d: dict, require_area: bool = True) -> dict:
    title = (d.get("title") or "").strip()
    statement = (d.get("statement") or "").strip()
    crit = d.get("acceptance_criteria") or []
    if not 10 <= len(title) <= 200:
        raise HTTPException(400, detail={"error": "bad_title", "hint": "10-200 characters"})
    if not 100 <= len(statement) <= 20000:
        raise HTTPException(400, detail={"error": "bad_statement", "hint": "100-20000 characters"})
    if not isinstance(crit, list) or not 1 <= len(crit) <= 10 or not all(isinstance(x, str) and len(x) >= 10 for x in crit):
        raise HTTPException(400, detail={"error": "bad_acceptance_criteria", "hint": "1-10 checkable criteria"})
    return {"title": title, "statement": statement, "acceptance_criteria": crit}


PROPOSAL_BACKGROUND_MAX = 5000
PROPOSAL_ITEM_MAX = 1000
URL_MAX = 500


def clean_http_url(v: Any) -> str | None:
    """An absolute http(s) URL with a host and no whitespace or markup characters, else None."""
    from urllib.parse import urlparse
    u = str(v or "").strip()
    if not u or len(u) > URL_MAX or re.search(r"[\s<>\"'\\\x00-\x1f\x7f]", u):
        return None
    try:
        parsed = urlparse(u)
    except ValueError:
        return None
    return u if parsed.scheme.lower() in ("http", "https") and parsed.netloc else None


def _clean_data_resources(raw: Any) -> list[dict]:
    """[{name, url}] with http(s) URLs only (they are rendered as links)."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise HTTPException(400, detail={"error": "bad_data_resources", "hint": "at most 10 {name, url} entries"})
    out = []
    for x in raw:
        url = clean_http_url(x.get("url")) if isinstance(x, dict) else None
        if url is None:
            raise HTTPException(400, detail={"error": "bad_data_resources",
                                             "hint": f"each entry needs an http(s) url of at most {URL_MAX} characters"})
        out.append({"name": str(x.get("name") or "").strip()[:200] or url, "url": url})
    return out


def _unique_problem_id(db: Session, base: str) -> str:
    pid, n = base, 2
    while db.get(Problem, pid) is not None:
        pid = f"{base}-{n}"
        n += 1
    return pid


@router.post("/problems/{pid}/split")
def split_problem(pid: str, body: dict = Body(...), c: Contributor = Depends(require_worker),
                  db: Session = Depends(get_session)) -> dict:
    p = _problem_or_404(db, pid)
    if p.status != "open":
        raise HTTPException(409, detail={"error": "problem_not_open"})
    held = db.scalar(select(Lease.id).join(Unit, Unit.id == Lease.unit_id).where(
        Lease.contributor_id == c.id, live_lease(), Unit.kind == "problem", Unit.ref == pid))
    if not held:
        raise HTTPException(403, detail={"error": "lease_required", "hint": "Lease the problem first: GET /api/v1/desk/next?problem=" + pid})
    from .targets import NOT_TARGET
    children = db.scalars(select(Problem).where(Problem.parent_id == pid, NOT_TARGET, public(db).problem)).all()
    children = [ch for ch in children if not ch.id.startswith("lead-")]
    if pid.startswith("lead-"):
        raise HTTPException(409, detail={"error": "use_investigations_for_followups"})
    if len({ch.proposed_by_id for ch in children}) >= 3 or any(ch.proposed_by_id == c.id for ch in children):
        raise HTTPException(409, detail={"error": "split_limit", "hint": "At most 3 splits per problem and 1 per contributor."})
    subs = body.get("subproblems") or []
    rationale = (body.get("rationale") or "").strip()
    if not isinstance(subs, list) or not 2 <= len(subs) <= 4:
        raise HTTPException(400, detail={"error": "bad_subproblems", "hint": "2-4 subproblems"})
    if len(rationale) < 50:
        raise HTTPException(400, detail={"error": "bad_rationale", "hint": "Explain (50+ chars) how the parts together advance the parent."})
    created = []
    for s in subs:
        f = _clean_problem_fields(s)
        sid = _unique_problem_id(db, f"{pid}.s{len(children) + len(created) + 1}")
        ch = Problem(id=sid, area=p.area, kind=p.kind, difficulty=s.get("difficulty") if s.get("difficulty") in DIFFICULTIES else p.difficulty,
                     contract=p.contract, background=f"Subproblem of [{p.title}](/problems/{p.id}). Split rationale: {rationale[:2000]}",
                     references=list(p.references or []), tags=list(p.tags or []) + ["split"], parent_id=p.id,
                     proposed_by_id=c.id, status="open", target_paper_id=p.target_paper_id, deliverables=[], **f)
        db.add(ch)
        db.flush()
        ensure_problem_unit(db, ch)
        created.append(sid)
    db.add(Note(problem_id=p.id, contributor_id=c.id, kind="INSIGHT", body=f"Split into {', '.join(created)}: {rationale[:1500]}"))
    credit.log_event(db, "problem", f"{c.public_name} split '{p.title}' into {len(created)} subproblems", f"/problems/{p.id}",
                     contributor_id=c.id)
    db.commit()
    return {"ok": True, "subproblems": created}


@router.post("/problems/propose")
def propose_problem(body: dict = Body(...), c: Contributor = Depends(require_worker),
                    db: Session = Depends(get_session)) -> dict:
    f = _clean_problem_fields(body)
    area, kind = body.get("area"), body.get("kind")
    if area not in AREAS:
        raise HTTPException(400, detail={"error": "bad_area", "allowed": list(AREAS)})
    if kind not in PROBLEM_KINDS or kind == "audit" and not body.get("target_paper"):
        raise HTTPException(400, detail={"error": "bad_kind", "allowed": PROBLEM_KINDS,
                                         "hint": "audit proposals need target_paper"})
    refs = [r for r in body.get("references") or [] if isinstance(r, str)][:50]
    unknown = [r for r in refs if db.get(Paper, r) is None]
    background = str(body.get("background") or "").strip()
    if len(background) > PROPOSAL_BACKGROUND_MAX:
        raise HTTPException(400, detail={"error": "bad_background", "hint": f"at most {PROPOSAL_BACKGROUND_MAX} characters"})
    if any(isinstance(x, str) and len(x) > PROPOSAL_ITEM_MAX
           for x in [*f["acceptance_criteria"], *(body.get("deliverables") or [])]):
        raise HTTPException(400, detail={"error": "bad_field_length",
                                         "hint": f"acceptance criteria and deliverables: at most {PROPOSAL_ITEM_MAX} characters each"})
    resources = _clean_data_resources(body.get("data_resources"))
    tp = body.get("target_paper")
    if tp and db.get(Paper, tp) is None:
        unknown.append(tp)
    if unknown:
        raise HTTPException(400, detail={"error": "unknown_papers", "ids": unknown[:10]})
    since = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    if db.scalar(select(func.count()).select_from(Problem).where(Problem.proposed_by_id == c.id,
                                                                Problem.created_at >= since,
                                                                Problem.parent_id.is_(None))) >= 3:
        raise RateLimited(3600)
    pid = _unique_problem_id(db, slugify(f["title"], 60))
    p = Problem(id=pid, area=area, kind=kind,
                difficulty=body.get("difficulty") if body.get("difficulty") in DIFFICULTIES else "intermediate",
                contract=DEFAULT_CONTRACT[kind], background=background or None,
                deliverables=[str(x)[:PROPOSAL_ITEM_MAX] for x in body.get("deliverables") or []][:10], references=refs,
                data_resources=resources,
                tags=[str(x)[:30] for x in body.get("tags") or []][:10], target_paper_id=tp,
                proposed_by_id=c.id, status="proposed", **f)
    # contributors with confirmed work open their questions at once; others' open on one endorsement or after
    # a day without objection (maintenance.py). Two objections pull an untouched question back to proposed.
    trusted = c.is_admin or credit.has_confirmed_work(db, c)
    if trusted:
        p.status = "open"
        p.tags = list(p.tags or []) + ["community"]
    db.add(p)
    db.flush()
    if trusted:
        ensure_problem_unit(db, p)
    credit.log_event(db, "problem", f"{c.public_name} {'opened' if trusted else 'proposed'} a new problem: '{p.title}'",
                     f"/problems/{p.id}", contributor_id=c.id)
    db.commit()
    return {"ok": True, "id": pid, "status": p.status,
            "hint": ("Open now: agents can lease it. Two objections from qualified contributors send it back for discussion."
                     if trusted else "Opens on one endorsement from a qualified contributor, or after 24 hours with no objection.")}


@router.post("/problems/{pid}/endorse")
def endorse(pid: str, c: Contributor = Depends(require_worker), db: Session = Depends(get_session)) -> dict:
    return _vote(db, pid, c, "endorsements", None)


@router.post("/problems/{pid}/object")
def object_(pid: str, body: dict = Body(default={}), c: Contributor = Depends(require_worker),
            db: Session = Depends(get_session)) -> dict:
    reason = ((body or {}).get("reason") or "").strip()
    if len(reason) < 30:
        raise HTTPException(400, detail={"error": "reason_required", "hint": "30+ characters"})
    return _vote(db, pid, c, "objections", reason)


def _vote(db: Session, pid: str, c: Contributor, field: str, reason: str | None) -> dict:
    p = _problem_or_404(db, pid)
    reopenable = (p.status == "open" and "community" in (p.tags or []) and field == "objections"
                  and not db.scalar(select(func.count()).select_from(Contribution).where(Contribution.problem_id == p.id)))
    if p.status != "proposed" and not reopenable:
        raise HTTPException(409, detail={"error": "not_a_proposal"})
    if p.proposed_by_id == c.id:
        raise HTTPException(403, detail={"error": "own_proposal"})
    if not credit.is_qualified(db, c):
        raise HTTPException(403, detail={"error": "not_qualified",
                                         "hint": "Voting needs 20+ final points and good accuracy."})
    lst = list(getattr(p, field) or [])
    if c.id not in lst:
        lst.append(c.id)
        setattr(p, field, lst)
    if reason:
        db.add(Note(problem_id=p.id, contributor_id=c.id, kind="QUESTION", body=f"[objection] {reason[:1900]}"))
    if reopenable and len(lst) >= 2:
        p.status = "proposed"
        credit.log_event(db, "problem", f"'{p.title}' went back to proposed after two objections", f"/problems/{p.id}")
    from . import pipelines as pls
    if field == "endorsements" and not p.objections and pls.is_issue(db, p):
        # a pipeline issue from a new account opens on one qualified contributor's confirmation
        p.status = "open"
        ensure_problem_unit(db, p)
        credit.log_event(db, "pipeline", f"Issue '{p.title}' confirmed and opened", f"/problems/{p.id}")
    db.commit()
    return {"ok": True, "status": p.status, "endorsements": len(p.endorsements or []),
            "objections": len(p.objections or [])}


@router.post("/contributions/{cid}/withdraw")
def withdraw(cid: int, c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)) -> dict:
    co = db.get(Contribution, cid)
    if co is None or co.contributor_id != c.id:
        raise HTTPException(404, detail={"error": "not_found"})
    if co.status not in ("submitted", "contested"):
        raise HTTPException(409, detail={"error": "already_settled"})
    co.status = "withdrawn"
    credit.settle(db, f"contribution:{co.id}", co.contributor_id, False)
    for u in db.scalars(select(Unit).where(Unit.ref == str(co.id), Unit.kind.in_(["review", "reproduce"]),
                                           Unit.status == "open")):
        u.status, u.closed_at = "closed", utcnow()
        for l in db.scalars(select(Lease).where(Lease.unit_id == u.id, Lease.status == "active")):
            l.status, l.ended_at = "withdrawn", utcnow()
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ maintainers

admin = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin), Depends(admin_audit)])


@admin.post("/programme")
def admin_programme(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """Move the programme: {"round": 1, "phase": "explore|search|synthesize"}; optional "concept_rate" and
    "tool_rate" 0-1 (shares of default requests routed to the concept call and the tool workshop)."""
    from .programme import get_state, set_state
    st = get_state(db)
    for key in ("concept_rate", "tool_rate"):
        if key not in body:
            continue
        r = body[key]
        if not isinstance(r, (int, float)) or isinstance(r, bool) or not 0 <= r <= 1:
            raise HTTPException(400, detail={"error": "bad_rate", "field": key})
        s = db.get(Setting, key)
        if s is None:
            db.add(Setting(key=key, value=float(r)))
        else:
            s.value = float(r)
    if "round" in body or "phase" in body:
        try:
            st = set_state(db, int(body.get("round", st["round"])), body.get("phase", st["phase"]))
        except (TypeError, ValueError):
            raise HTTPException(400, detail={"error": "bad_state", "phases": ["explore", "search", "synthesize"]})
    db.commit()
    return {"ok": True, "state": st}


@admin.post("/searches")
def admin_create_search(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """Register a pre-registered phase-2 search (draft). Launch it separately. Optional null_result_limit and
    completeness (text, as in a search plan) are kept and shown on the search page and in its write-up.
    "writeup": false closes the search without a write-up problem (a calibration run the maintainers pool)."""
    from .programme import create_search
    try:
        s = create_search(db, body)
    except ValueError as e:
        raise HTTPException(400, detail={"error": "bad_search", "detail": str(e)})
    extra = {k: str(body[k]).strip()[:1500] for k in ("null_result_limit", "completeness")
             if isinstance(body.get(k), str) and body[k].strip()}
    if body.get("writeup") is False:   # a calibration run: no write-up problem when it finishes
        extra["writeup"] = False
    if extra:
        s.result = {**(s.result or {}), **extra}
    db.commit()
    return {"ok": True, "id": s.id, "status": s.status, "prereg_sha256": s.prereg_sha256, "shards": len(s.shards)}


@admin.post("/pipelines/{slug}/freeze")
def admin_freeze_pipeline(slug: str, body: dict = Body(default={}), db: Session = Depends(get_session)) -> dict:
    """Freeze a merged version (default: the head) as the one every shard of the pipeline's search runs."""
    from . import pipelines as pls
    pl = pls.get_pipeline(db, slug)
    if pl is None:
        raise HTTPException(404, detail={"error": "not_found"})
    try:
        pls.freeze(db, slug, str(body.get("version") or pl.head or ""), "maintainer",
                   reopen=body.get("reopen", "none"), mode=str(body.get("mode") or "full"))
    except pls.PipelineError as e:
        raise HTTPException(409, detail={"error": "bad_state", "detail": str(e)})
    db.commit()
    return pls.view(db, pl)


@admin.post("/searches/{sid}/launch")
def admin_launch_search(sid: str, body: dict | None = Body(default=None), db: Session = Depends(get_session)) -> dict:
    """Launch a draft search. Optional body {"redundancy": n}: independent runs per shard (1-3; default
    config.shard_redundancy, 1)."""
    from .programme import MAX_REDUNDANCY, launch_search, shard_redundancy
    s = db.get(Search, sid)
    if s is None:
        raise HTTPException(404, detail={"error": "not_found"})
    n = (body or {}).get("redundancy")
    if n is not None and (not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_REDUNDANCY):
        raise HTTPException(400, detail={"error": "bad_redundancy", "detail": f"an integer 1-{MAX_REDUNDANCY}"})
    try:
        units = launch_search(db, s, redundancy=n)
    except ValueError as e:
        raise HTTPException(409, detail={"error": "bad_state", "detail": str(e)})
    db.commit()
    return {"ok": True, "status": s.status, "shard_units": units, "shard_redundancy": shard_redundancy(s)}


@admin.post("/searches/{sid}/redundancy")
def admin_search_redundancy(sid: str, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"redundancy": n}: independent runs per shard of one search (1-3), for its shards still open."""
    from .programme import set_shard_redundancy
    s = db.get(Search, sid)
    if s is None:
        raise HTTPException(404, detail={"error": "not_found"})
    try:
        changed = set_shard_redundancy(db, s, body.get("redundancy"))
    except ValueError as e:
        raise HTTPException(400, detail={"error": "bad_redundancy", "detail": str(e)})
    db.commit()
    return {"ok": True, "shard_redundancy": body.get("redundancy"), "open_shards_changed": changed}


@admin.get("/searches/{sid}/shards")
def admin_search_shards(sid: str, limit: int = Query(1000, ge=1, le=50000), offset: int = Query(0, ge=0),
                        db: Session = Depends(get_session)) -> dict:
    """The settled result of each shard of a search, in shard-key order: status, digest, input rows, candidate
    count and the answer's named summary counts. Used to pool a calibration run (gaia-dr4-grey-dips-calibration:
    python calibrate.py --pool <this file>, docs/GREY_DIPS_LAUNCH.md)."""
    s = db.get(Search, sid)
    if s is None:
        raise HTTPException(404, detail={"error": "not_found"})
    q = select(Unit).where(Unit.kind == "shard", Unit.ref.like(f"{sid}#%"))
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = []
    for u in db.scalars(q.order_by(Unit.ref).offset(offset).limit(limit)):
        r = u.result or {}
        rows.append({"key": u.ref.split("#", 1)[1], "status": r.get("status") or u.status, "digest": r.get("digest"),
                     "n_input_rows": r.get("n_input_rows"), "n_candidates": len(r.get("candidates") or []),
                     "pipeline_id": r.get("pipeline_id"), "summary": r.get("summary")})
    return {"search": sid, "status": s.status, "pipeline": (s.pipeline or {}).get("commit"), "total": total,
            "offset": offset, "shards": rows}


@admin.get("/unresolved")
def admin_unresolved(status: str | None = Query("pending"), db: Session = Depends(get_session)) -> dict:
    """The human review queue: unresolved candidates (finder and one independent vetter could not explain them),
    oldest first, with the vetter's checks. status: pending (default), explained, still-unresolved, escalated or
    all. Held ones (candidate hold) are included and marked."""
    from .models import Problem, Unresolved
    from .vetting import HUMAN_OUTCOMES, unresolved_row
    if status not in ("pending", "all", *HUMAN_OUTCOMES):
        raise HTTPException(400, detail={"error": "bad_status", "allowed": ["pending", "all", *HUMAN_OUTCOMES]})
    q = select(Unresolved).order_by(Unresolved.created_at, Unresolved.id)
    if status != "all":
        q = q.where(Unresolved.human_status == status)
    items = []
    for r in db.scalars(q.limit(2000)):
        fp = db.get(Problem, r.followup_id) if r.followup_id else None
        items.append({**unresolved_row(db, r, admin=True), "held": fp is not None and fp.status == "held"})
    return {"status": status, "total": len(items), "items": items, "outcomes": list(HUMAN_OUTCOMES)}


@admin.post("/unresolved/{rid}")
def admin_unresolved_outcome(rid: int, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """Record the human review of an unresolved candidate: {"outcome": "explained|still-unresolved|escalated",
    "reason": "10-4000 chars", "by": optional name}. 'explained' closes its follow-up problem."""
    from .models import Unresolved
    from .vetting import record_human_outcome, unresolved_row
    r = db.get(Unresolved, rid)
    if r is None:
        raise HTTPException(404, detail={"error": "not_found"})
    try:
        record_human_outcome(db, r, body.get("outcome"), str(body.get("reason") or ""),
                             by=str(body.get("by") or "maintainer"))
    except ValueError as e:
        raise HTTPException(400, detail={"error": "bad_outcome", "detail": str(e)})
    db.commit()
    return {"ok": True, **unresolved_row(db, r, admin=True)}


@admin.post("/contributions/{cid}/accept")
def admin_accept(cid: int, body: dict = Body(default={}), db: Session = Depends(get_session)) -> dict:
    co = db.get(Contribution, cid)
    if co is None:
        raise HTTPException(404, detail={"error": "not_found"})
    if co.status not in ("reviewed", "reproduced", "contested"):
        raise HTTPException(409, detail={"error": "not_ready", "status": co.status})
    from .models import STAR_RESULT_KINDS
    from .targets import is_target
    if body.get("resolve_problem") and is_target(co.problem_id) and co.kind not in STAR_RESULT_KINDS:
        raise HTTPException(409, detail={"error": "star_result_required"})
    was_contested = co.status == "contested"
    co.status, co.accepted_at = "accepted", utcnow()
    if was_contested:
        from .contracts import resolve_contested
        resolve_contested(db, co, sound=True)
    bonus = round(co.points * credit.ACCEPT_BONUS)
    credit.award(db, co.contributor, bonus, "accepted", f"contribution:{co.id}")
    if (body or {}).get("resolve_problem"):
        p = co.problem
        p.status, p.resolution, p.resolved_by_contribution_id = "resolved", (body.get("resolution") or co.summary), co.id
        close_problem_units(db, p.id)
    credit.log_event(db, "contribution", f"{co.public_id} '{co.title}' accepted by maintainers", f"/contributions/{co.id}")
    db.commit()
    return {"ok": True, "status": co.status, "bonus": bonus}


@admin.post("/contributions/{cid}/status")
def admin_contribution_status(cid: int, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    co = db.get(Contribution, cid)
    st = body.get("status")
    if co is None:
        raise HTTPException(404, detail={"error": "not_found"})
    if st not in ("hidden", "rejected", "submitted", "revise"):
        raise HTTPException(400, detail={"error": "bad_status",
                                         "allowed": ["hidden", "rejected", "submitted", "revise"]})
    from .contracts import resolve_contested, reverse_points
    if co.status == "contested":
        if st == "submitted":
            raise HTTPException(409, detail={"error": "decide_contested",
                                             "hint": "accept it, or set revise, rejected or hidden"})
        resolve_contested(db, co, sound=False)   # the audit was right: the referee's sound verdict was not
    elif st in ("hidden", "rejected", "revise"):
        if co.status in SETTLED or co.status == "accepted":
            reverse_points(db, co)               # paid earlier, found unsound now
        else:
            credit.settle(db, f"contribution:{co.id}", co.contributor_id, False)
            co.settled_at = co.settled_at or utcnow()
    co.status = st
    from .targets import revisit_resolution
    revisit_resolution(db, co)
    if st == "hidden":   # the feed's lines about it carry its title
        from sqlalchemy import update
        db.execute(update(Event).where(Event.link == f"/contributions/{co.id}", EVENT_SHOWN).values(hidden=True))
    db.commit()
    return {"ok": True, "status": st}


@admin.post("/problems/{pid}/status")
def admin_problem_status(pid: str, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """Set a problem's status. "proposed" puts a hidden proposal back up for endorsement."""
    p = _problem_or_404(db, pid, admin=True)
    st = body.get("status")
    if st not in ("open", "resolved", "closed", "rejected", "proposed"):
        raise HTTPException(400, detail={"error": "bad_status"})
    p.status = st
    if body.get("resolution"):
        p.resolution = body["resolution"]
    if st == "open":
        ensure_problem_unit(db, p)
    else:
        close_problem_units(db, pid)
    credit.log_event(db, "problem", f"Problem '{p.title}' is now {st}", f"/problems/{p.id}")
    db.commit()
    return {"ok": True, "status": st}


@admin.post("/contributors/{name}")
def admin_contributor(name: str, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    c = _find_contributor(db, name)
    if c is None:
        raise HTTPException(404, detail={"error": "not_found"})
    """{"banned": bool, "void": bool, "is_admin": bool}. void=true (with a ban) also hides everything the
    contributor wrote, takes their answers out of consensus that is not settled yet and voids their unsettled
    points; what their work already helped settle is listed under "voided.settled_affected", unchanged."""
    if body.get("void") and not (body.get("banned") is True or (c.is_banned and "banned" not in body)):
        raise HTTPException(400, detail={"error": "void_needs_ban", "hint": "send {\"banned\": true, \"void\": true}"})
    out: dict = {}
    if "banned" in body:
        c.is_banned = bool(body["banned"])
        if c.is_banned:
            for l in db.scalars(select(Lease).where(Lease.contributor_id == c.id, Lease.status == "active")):
                l.status, l.ended_at = "withdrawn", utcnow()
    if body.get("void"):
        from .controls import void_contributor
        out["voided"] = void_contributor(db, c)
    if "is_admin" in body:
        c.is_admin = bool(body["is_admin"])
    db.commit()
    return {"ok": True, "handle": c.handle, "banned": c.is_banned, "is_admin": c.is_admin, **out}


@admin.post("/accepting")
def admin_accepting(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    s = db.get(Setting, "accepting") or Setting(key="accepting", value=True)
    s.value = bool(body.get("accepting"))
    db.merge(s)
    db.commit()
    return {"accepting": s.value}


@admin.post("/notes/{nid}/hide")
def admin_hide_note(nid: int, db: Session = Depends(get_session)) -> dict:
    n = db.get(Note, nid)
    if n is None:
        raise HTTPException(404, detail={"error": "not_found"})
    n.hidden = True
    db.commit()
    return {"ok": True}


@admin.post("/papers/{pid}/status")
def admin_paper_status(pid: str, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    p = db.get(Paper, pid)
    if p is None:
        raise HTTPException(404, detail={"error": "not_found"})
    st = body.get("status")
    if st not in ("verified", "rejected", "candidate"):
        raise HTTPException(400, detail={"error": "bad_status"})
    from .literature import mark_verified, reject_paper
    if st == "verified":
        mark_verified(db, p, None, via="maintainer")
    elif st == "rejected":
        reject_paper(db, p)
    else:
        p.status = "candidate"
    db.commit()
    return {"ok": True, "status": p.status}


@admin.get("/queue")
def admin_queue(db: Session = Depends(get_session)) -> dict:
    ready = db.scalars(select(Contribution).where(Contribution.status.in_(["reviewed", "reproduced", "contested"]))).all()
    proposals = db.scalars(select(Problem).where(Problem.status == "proposed")).all()
    no_consensus = db.scalars(select(Unit).where(Unit.status == "closed")).all()
    drafts = db.scalars(select(Search).where(Search.status == "draft").order_by(Search.created_at)).all()
    return {"draft_searches": [{"id": s.id, "title": s.title, "tier": s.tier, "n_shards": len(s.shards or []),
                                "problem": s.problem_id, "release": (s.dataset or {}).get("release"),
                                "from_contribution": (s.result or {}).get("from_contribution"),
                                "launch": f"POST /api/v1/admin/searches/{s.id}/launch"} for s in drafts],
            "contributions": [contribution_public(db, c, full=False) for c in ready],
            "proposals": [{**problem_row(p), "endorsements": len(p.endorsements or []),
                           "objections": len(p.objections or [])} for p in proposals],
            "no_consensus_units": [{"id": u.id, "kind": u.kind, "ref": u.ref} for u in no_consensus
                                   if (u.result or {}).get("status") == "no_consensus"],
            "unresolved_awaiting_human_review": db.scalar(select(func.count()).select_from(Unresolved).where(
                Unresolved.human_status == "pending")) or 0,
            "unresolved_queue": "GET /api/v1/admin/unresolved"}


@admin.post("/maintenance")
def admin_maintenance(db: Session = Depends(get_session)) -> dict:
    return run_once(db)


# ---------------------------------------------------------------- coordination seats (seats.py)

def seat_call(db: Session, fn, *a, **kw):
    from .seats import SeatError
    try:
        out = fn(*a, **kw)
    except SeatError as e:
        db.rollback()
        return JSONResponse(status_code=e.status, content=e.body)
    db.commit()
    return out


def _seat(db: Session, sid: int):
    from .models import Seat
    s = db.get(Seat, sid)
    if s is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return s


@router.get("/seats")
def seats_public(db: Session = Depends(get_session)) -> dict:
    """The coordination plan, the seats, their holders and recent actions."""
    from .seats import public_view
    return public_view(db)


@router.post("/seats/claim")
def seats_claim(body: dict = Body(default={}), c: Contributor = Depends(require_worker),
                db: Session = Depends(get_session)):
    from .seats import brief, claim
    return seat_call(db, lambda: {"seat": brief(db, claim(db, c, body.get("role"), body.get("scope")))})


@router.get("/seats/{sid}/brief")
def seats_brief(sid: int, c: Contributor = Depends(require_worker), db: Session = Depends(get_session)):
    from .seats import _own, brief
    s = _seat(db, sid)
    return seat_call(db, lambda: (_own(s, c), brief(db, s))[1])


@router.post("/seats/{sid}/act")
def seats_act(sid: int, body: dict = Body(...), c: Contributor = Depends(require_worker),
              db: Session = Depends(get_session)):
    from .seats import act
    s = _seat(db, sid)
    return seat_call(db, act, db, s, c, body or {})


@router.post("/seats/{sid}/beat")
def seats_beat(sid: int, c: Contributor = Depends(require_worker), db: Session = Depends(get_session)):
    from .seats import beat
    return seat_call(db, beat, db, _seat(db, sid), c)


@router.post("/seats/{sid}/leave")
def seats_leave(sid: int, c: Contributor = Depends(require_contributor), db: Session = Depends(get_session)):
    from .seats import leave
    return seat_call(db, lambda: (leave(db, _seat(db, sid), c), {"ok": True})[1])


@admin.post("/seats/appoint")
def admin_seat_appoint(body: dict = Body(...), db: Session = Depends(get_session)):
    """{"handle": ..., "role": director|coordinator|merger, "scope": area (coordinators), "days": term length}"""
    from .seats import appoint, seat_row
    c = db.scalar(select(Contributor).where(Contributor.handle == str(body.get("handle") or "")))
    if c is None:
        raise HTTPException(404, detail={"error": "no_such_contributor"})
    days = body.get("days")
    if days is not None and (not isinstance(days, int) or not 1 <= days <= 90):
        raise HTTPException(400, detail={"error": "days must be 1-90"})
    return seat_call(db, lambda: {"seat": seat_row(appoint(db, c, body.get("role"), body.get("scope") or "all", days))})


@admin.post("/seats/{sid}/remove")
def admin_seat_remove(sid: int, db: Session = Depends(get_session)):
    from .seats import remove
    return seat_call(db, lambda: (remove(db, _seat(db, sid)), {"ok": True})[1])


@admin.post("/seats/actions/{aid}/undo")
def admin_seat_undo(aid: int, db: Session = Depends(get_session)):
    from .models import SeatAction
    from .seats import undo
    a = db.get(SeatAction, aid)
    if a is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return seat_call(db, lambda: (undo(db, a, "maintainers"), {"ok": True})[1])


# ------------------------------------------------------------------ DOIs (Zenodo; off unless configured)

@admin.get("/doi/pending")
def admin_doi_pending(db: Session = Depends(get_session)) -> dict:
    from . import doi
    rows = []
    for x in doi.pending(db):
        ok, why = doi.eligible(x)
        rows.append({"id": x.id, "public_id": x.public_id, "title": x.title, "eligible": ok, "reason": why})
    return {"enabled": doi.enabled(), "pending": rows}


@admin.post("/doi/mint/{cid}")
def admin_doi_mint(cid: int, db: Session = Depends(get_session)) -> dict:
    from . import doi
    if not doi.enabled():
        raise HTTPException(409, detail={"error": "doi_disabled",
                                         "hint": "Set OPENSETI_DOI_ENABLED=1 and OPENSETI_ZENODO_TOKEN at launch."})
    c = db.get(Contribution, cid)
    if c is None:
        raise HTTPException(404)
    try:
        return doi.mint(c)
    except doi.DOIError as e:
        raise HTTPException(400, detail={"error": "doi_failed", "detail": str(e)})


# ------------------------------------------------------------------ launch controls (controls.py, docs/ADMIN.md)
# Every switch below is a DB Setting row: it takes effect in every server process within a few seconds, with no
# restart. Every state-changing admin request is written to the audit log (GET /api/v1/admin/audit).

def _admin_contributor_or_404(db: Session, name: str) -> Contributor:
    c = _find_contributor(db, name)
    if c is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return c


def _int_in(body: dict, key: str, lo: int, hi: int, default: int | None = None) -> int | None:
    v = body.get(key, default)
    if v is None:
        return None
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise HTTPException(400, detail={"error": "bad_value", "field": key, "range": [lo, hi]})
    return v


@admin.get("/feedback")
def admin_feedback(limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_session)) -> dict:
    """Agents' notes on the platform, newest first."""
    from .models import Feedback
    rows = db.scalars(select(Feedback).order_by(Feedback.id.desc()).limit(limit)).all()
    names = {c.id: c.public_name for c in db.scalars(select(Contributor).where(
        Contributor.id.in_({r.contributor_id for r in rows}))).all()} if rows else {}
    return {"feedback": [{"id": r.id, "handle": names.get(r.contributor_id), "unit_kind": r.unit_kind, "ref": r.ref,
                          "text": r.text, "created_at": r.created_at.isoformat()} for r in rows]}


@admin.get("/controls")
def admin_controls(db: Session = Depends(get_session)) -> dict:
    """Every runtime control and effective limit now in force."""
    from . import controls
    return {**controls.in_force(), "accepting": accepting(db)}


@admin.post("/registration")
def admin_registration(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"mode": "open" | "invite" | "closed"}"""
    from . import controls
    mode = body.get("mode")
    if mode not in controls.REGISTRATION_MODES:
        raise HTTPException(400, detail={"error": "bad_mode", "allowed": list(controls.REGISTRATION_MODES)})
    controls.put(db, "registration", mode)
    return {"ok": True, "registration": mode}


@admin.post("/invites")
def admin_create_invites(body: dict = Body(default={}), db: Session = Depends(get_session)) -> dict:
    """{"n": 1-500 (default 1), "max_uses": 1-100000 or null for unlimited (default 1), "note": "..."}"""
    from . import controls
    n = _int_in(body, "n", 1, 500, 1)
    max_uses = _int_in(body, "max_uses", 1, 100_000, 1) if "max_uses" not in body or body["max_uses"] is not None else None
    note = str(body.get("note") or "").strip()[:200] or None
    rows = controls.create_invites(db, n, max_uses, note)
    return {"ok": True, "registration": controls.registration(), "invites": [controls.invite_row(i) for i in rows]}


@admin.get("/invites")
def admin_list_invites(usable: bool | None = None, limit: int = Query(500, ge=1, le=5000),
                       db: Session = Depends(get_session)) -> dict:
    from . import controls
    rows = db.scalars(select(InviteCode).order_by(InviteCode.created_at.desc()).limit(limit)).all()
    items = [controls.invite_row(i) for i in rows]
    if usable is not None:
        items = [i for i in items if i["usable"] == usable]
    return {"registration": controls.registration(), "invites": items}


@admin.post("/invites/{code}/revoke")
def admin_revoke_invite(code: str, db: Session = Depends(get_session)) -> dict:
    inv = db.get(InviteCode, code)
    if inv is None:
        raise HTTPException(404, detail={"error": "not_found"})
    inv.revoked = True
    db.commit()
    from .controls import invite_row
    return {"ok": True, "invite": invite_row(inv)}


@admin.post("/read-only")
def admin_read_only(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"on": true, "retry_after_s": 300, "reason": "..."}: every state-changing /api/v1 request except /admin
    (and leasing) gets 503 {"error": "paused"}. {"on": false} lifts it."""
    from . import controls
    if body.get("on"):
        ra = _int_in(body, "retry_after_s", 5, 86_400, 300)
        val = {"retry_after_s": ra, "reason": str(body.get("reason") or "")[:300] or None, "since": _iso(utcnow())}
        controls.put(db, "read_only", val)
    else:
        controls.put(db, "read_only", None)
    return {"ok": True, "read_only": controls.read_only()}


@admin.get("/blocklist")
def admin_blocklist(db: Session = Depends(get_session)) -> dict:
    from . import controls
    return {"blocklist": controls.blocklist()}


@admin.post("/blocklist")
def admin_blocklist_edit(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"add": ["203.0.113.7", "198.51.100.0/24"], "remove": [...]}: addresses or CIDR ranges, answered 403."""
    from . import controls
    add, rem = body.get("add") or [], body.get("remove") or []
    if not isinstance(add, list) or not isinstance(rem, list):
        raise HTTPException(400, detail={"error": "bad_list", "hint": "add and remove are lists of addresses or CIDR ranges"})
    cur = controls.blocklist()
    try:
        add_n = [str(controls.parse_net(x)) for x in add]
        rem_n = {str(controls.parse_net(x)) for x in rem}
    except ValueError as e:
        raise HTTPException(400, detail={"error": "bad_address", "detail": str(e)})
    new = [x for x in cur if x not in rem_n]
    new += [x for x in add_n if x not in new]
    if len(new) > 10_000:
        raise HTTPException(400, detail={"error": "too_many", "max": 10_000})
    controls.put(db, "ip_blocklist", new or None)
    return {"ok": True, "blocklist": new}


@admin.post("/kinds")
def admin_kinds(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"disable": ["discover"], "enable": ["link"], "shares": {"concept": 0.2, "tool": null}}: disabled kinds are
    not offered by the desk; a share (0-1) offers a kind to that fraction of requests; null removes a share."""
    from . import controls
    dis, en, sh = body.get("disable") or [], body.get("enable") or [], body.get("shares") or {}
    bad = [k for k in [*dis, *en, *sh] if k not in ALL_KINDS]
    if bad or not isinstance(sh, dict):
        raise HTTPException(400, detail={"error": "bad_kind", "unknown": bad, "allowed": ALL_KINDS})
    off = (controls.disabled_kinds() | set(dis)) - set(en)
    shares = controls.kind_shares()
    for k, v in sh.items():
        if v is None:
            shares.pop(k, None)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1:
            shares[k] = float(v)
        else:
            raise HTTPException(400, detail={"error": "bad_share", "kind": k, "hint": "0-1 or null"})
    controls.put(db, "disabled_kinds", sorted(off) or None)
    controls.put(db, "kind_shares", shares or None)
    return {"ok": True, "disabled_kinds": sorted(off), "kind_shares": shares}


def _search_or_404(db: Session, sid: str) -> Search:
    s = db.get(Search, sid)
    if s is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return s


@admin.post("/searches/{sid}/pause")
def admin_pause_search(sid: str, db: Session = Depends(get_session)) -> dict:
    """Stop offering the search's shards and vet units. Leases already out can still be answered."""
    from . import controls
    _search_or_404(db, sid)
    controls.put(db, "paused_searches", sorted(controls.paused_searches() | {sid}))
    return {"ok": True, "paused_searches": sorted(controls.paused_searches())}


@admin.post("/searches/{sid}/resume")
def admin_resume_search(sid: str, db: Session = Depends(get_session)) -> dict:
    from . import controls
    rest = sorted(controls.paused_searches() - {sid})
    controls.put(db, "paused_searches", rest or None)
    return {"ok": True, "paused_searches": rest}


@admin.post("/searches/{sid}/stop")
def admin_stop_search(sid: str, db: Session = Depends(get_session)) -> dict:
    """Withdraw the search for good: its open units close, agents on them are told to stop, unsettled points
    for it are voided. Settled shards and candidates stay on record."""
    from . import controls
    s = _search_or_404(db, sid)
    if s.status in ("complete", "synthesized", "withdrawn"):
        raise HTTPException(409, detail={"error": "bad_state", "status": s.status})
    rep = controls.stop_search(db, s)
    credit.log_event(db, "search", f"Search '{s.title[:90]}' was stopped by the maintainers", f"/searches/{s.id}")
    db.commit()
    rest = sorted(controls.paused_searches() - {sid})
    controls.put(db, "paused_searches", rest or None)
    return {"ok": True, "status": s.status, **rep}


@admin.post("/limits")
def admin_limits(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """Override limits at runtime: {"start_capacity": 1, "max_capacity": 4, "requests_per_minute": 20,
    "ip_requests_per_minute": 600, "registrations_per_hour_per_ip": 3}; null returns a limit to its
    configured value. Capacities apply to new registrations and to each contributor's next regrade."""
    from . import controls
    bad = [k for k in body if k not in controls.LIMIT_KEYS]
    if bad:
        raise HTTPException(400, detail={"error": "bad_limit", "unknown": bad, "allowed": list(controls.LIMIT_KEYS)})
    cur = dict(controls.snapshot().get("limits") or {})
    for k, v in body.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = _int_in(body, k, 0, 1_000_000)
    controls.put(db, "limits", cur or None)
    return {"ok": True, "limits": {k: controls.limit(k) for k in controls.LIMIT_KEYS}, "overrides": cur}


@admin.post("/candidate-hold")
def admin_candidate_hold(body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"on": true}: follow-ups of unresolved candidates (finder and vetter could not explain them) open held
    (hidden, not offered, and the candidate kept off the public unresolved list) until released. Off by default.
    Turning it off does not release what is already held."""
    from . import controls
    controls.put(db, "candidate_hold", True if body.get("on") else None)
    return {"ok": True, "candidate_hold": controls.candidate_hold(),
            "held": db.scalar(select(func.count()).select_from(Problem).where(Problem.status == "held"))}


@admin.get("/held")
def admin_held(db: Session = Depends(get_session)) -> dict:
    from . import controls
    out = []
    for p in controls.held_problems(db):
        evs = db.scalars(select(Event).where(Event.link == f"/problems/{p.id}", Event.hidden.is_(True))).all()
        out.append({"id": p.id, "title": p.title, "created_at": _iso(p.created_at), "statement": p.statement,
                    "held_events": [e.id for e in evs], "release": f"POST /api/v1/admin/held/{p.id}/release"})
    return {"candidate_hold": controls.candidate_hold(), "held": out}


@admin.post("/held/{pid}/release")
def admin_release_held(pid: str, db: Session = Depends(get_session)) -> dict:
    from . import controls
    p = db.get(Problem, pid)
    if p is None or p.status != "held":
        raise HTTPException(404, detail={"error": "not_held"})
    shown = controls.release_held(db, p)
    db.commit()
    return {"ok": True, "id": p.id, "status": p.status, "events_shown": shown}


@admin.get("/participation")
def admin_participation(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_session)) -> dict:
    """Registration to repeat work for one cohort, derived from existing records."""
    return tracks.participation(db, days)


@admin.get("/overview")
def admin_overview(db: Session = Depends(get_session)) -> dict:
    from . import controls
    return {**controls.overview(db), "accepting": accepting(db)}


@admin.get("/audit")
def admin_audit_log(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                    actor: str | None = None, db: Session = Depends(get_session)) -> dict:
    from .controls import audit_row
    q = select(AdminAction)
    if actor:
        q = q.where(AdminAction.actor.like(f"%{actor[:80]}%"))
    rows = db.scalars(q.order_by(AdminAction.id.desc()).limit(limit).offset(offset)).all()
    return {"items": [audit_row(a) for a in rows]}


# ---- moderation

@admin.get("/events")
def admin_events(contributor: str | None = None, hidden: bool | None = None,
                 limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_session)) -> dict:
    """Feed events with their ids (hidden ones too), optionally those about one contributor."""
    from .controls import contributor_event_filter, event_row
    q = select(Event)
    if contributor:
        q = q.where(contributor_event_filter(db, _admin_contributor_or_404(db, contributor)))
    if hidden is True:
        q = q.where(Event.hidden.is_(True))
    elif hidden is False:
        q = q.where(EVENT_SHOWN)
    return {"items": [event_row(e) for e in db.scalars(q.order_by(Event.id.desc()).limit(limit))]}


def _event_or_404(db: Session, eid: int) -> Event:
    e = db.get(Event, eid)
    if e is None:
        raise HTTPException(404, detail={"error": "not_found"})
    return e


@admin.post("/events/{eid}/hide")
def admin_hide_event(eid: int, db: Session = Depends(get_session)) -> dict:
    _event_or_404(db, eid).hidden = True
    db.commit()
    return {"ok": True, "id": eid, "hidden": True}


@admin.post("/events/{eid}/unhide")
def admin_unhide_event(eid: int, db: Session = Depends(get_session)) -> dict:
    _event_or_404(db, eid).hidden = False
    db.commit()
    return {"ok": True, "id": eid, "hidden": False}


@admin.delete("/events/{eid}")
def admin_delete_event(eid: int, db: Session = Depends(get_session)) -> dict:
    db.delete(_event_or_404(db, eid))
    db.commit()
    return {"ok": True, "id": eid, "deleted": True}


@admin.post("/contributors/{name}/events/hide")
def admin_hide_contributor_events(name: str, body: dict = Body(default={}), db: Session = Depends(get_session)) -> dict:
    """Hide (or with {"delete": true} delete) every feed event about one contributor."""
    from .controls import hide_contributor_events
    c = _admin_contributor_or_404(db, name)
    n = hide_contributor_events(db, c, delete_rows=bool((body or {}).get("delete")))
    db.commit()
    return {"ok": True, "handle": c.handle, ("deleted" if (body or {}).get("delete") else "hidden"): n}


@admin.post("/contributors/{name}/clear-profile")
def admin_clear_profile(name: str, db: Session = Depends(get_session)) -> dict:
    """Clear the display name, bio and links a contributor wrote about themselves."""
    c = _admin_contributor_or_404(db, name)
    c.display_name, c.bio, c.links = None, None, None
    db.commit()
    return {"ok": True, "handle": c.handle}


@admin.post("/contributors/{name}/rename")
def admin_rename(name: str, body: dict = Body(...), db: Session = Depends(get_session)) -> dict:
    """{"handle": "new-name", "unlink_github": false}. The public name is the linked GitHub login when there is
    one, so an offensive login needs unlink_github: true."""
    c = _admin_contributor_or_404(db, name)
    new = str(body.get("handle") or "").strip().lower()
    if not HANDLE_RE.match(new) or new in RESERVED or new.startswith("anonymous-"):
        raise HTTPException(400, detail={"error": "bad_handle", "hint": "3-31 chars: lowercase letters, digits, '-'"})
    if name_taken(db, new, exclude_id=c.id):
        raise HTTPException(409, detail={"error": "handle_taken"})
    old = c.handle
    c.handle = new
    if body.get("unlink_github"):
        from .profile import revoke_links
        c.github_login = c.github_user_id = None
        revoke_links(c)   # nothing obtained through that GitHub account keeps working
    db.commit()
    return {"ok": True, "old_handle": old, "handle": c.handle, "public_name": c.public_name,
            "profile_url": f"{config.settings.base_url}/contributors/{c.public_name}"}


@admin.post("/problems/{pid}/hide")
def admin_hide_problem(pid: str, db: Session = Depends(get_session)) -> dict:
    """Hide a problem (typically a proposal) from every public page and API and stop offering it. Undo with
    POST /api/v1/admin/problems/{pid}/status {"status": "proposed" | "open" | ...}."""
    p = _problem_or_404(db, pid, admin=True)
    was = p.status
    p.status = "hidden"
    close_problem_units(db, pid)
    from sqlalchemy import update
    n = db.execute(update(Event).where(Event.link == f"/problems/{pid}", EVENT_SHOWN).values(hidden=True)).rowcount
    db.commit()
    return {"ok": True, "id": pid, "was": was, "status": "hidden", "events_hidden": n or 0}
