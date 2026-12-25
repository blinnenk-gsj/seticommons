"""Public GitHub embeds and opt-in, reproducible research archive records."""
import hashlib
import json
import re

from fastapi import HTTPException, Request, Response
from sqlalchemy import func, select

from . import community, config
from .contracts import POSITIVE, SETTLED_POSITIVE, audit_pending, is_audit, reproduction_opened
from .credit import can_vote
from .models import Contribution, Review
from .profile import is_anonymous
from .security import find_contributor
from .visibility import public


def linked(c):
    return bool(c and not c.is_banned and not is_anonymous(c)
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", c.github_login or ""))


def archive(c):
    """Allowlist public fields. Never include referee identities, comments or agent credentials."""
    base = config.settings.base_url
    author = c.contributor
    data = {
        "id": c.public_id, "github": author.github_login, "submitted": c.created_at.date().isoformat(),
        "question": c.problem.title, "title": c.title, "summary": c.summary,
        "kind": c.kind, "status_at_export": c.status, "model": c.model,
        "papers": c.references or [], "builds_on": c.uses or [],
        "record": f"{base}/contributions/{c.id}",
        "certificate": f"{base}/api/v1/certificates/{c.id}",
    }
    if author.orcid:
        data["orcid_self_asserted"] = author.orcid
    return json.dumps(data, ensure_ascii=True, indent=2) + "\n"


def can_submit(c):
    """Call only for records that already passed the public visibility check."""
    return bool(c and c.status in {"submitted", *SETTLED_POSITIVE} and linked(c.contributor))


def proposal(c):
    """Local handoff for the author. Receiving a desk answer never grants GitHub access."""
    command = f"python seticommons.py github-pr {c.id}"
    return {
        "state": "awaiting_client",
        "merge_status": f"{config.settings.base_url}/contributions/{c.id}/merge.json",
        "next_step": "Use existing session permission or ask once before publishing. One PR follows independent review through merge. Never submit a second answer.",
        "author": c.contributor.github_login,
        "instructions": f"{config.settings.base_url}/contributions/{c.id}#submission-pr",
        "check": command + " --check",
        "publish": command + " --publish",
        "note": "Desk submission saved. Only publish with explicit permission from the author. "
                "Use the linked author's local GitHub CLI. If GitHub fails, retry only github-pr.",
    }


def submission_json(c):
    """Stable public research proposal, separate from the post-audit certificate."""
    # A public author can propose the original report immediately. Never copy
    # reviewers, audit state, verdicts, contact details or private answer fields.
    data = {
        "type": "SETI Commons submission",
        "id": c.public_id, "github": c.contributor.github_login,
        "record": f"{config.settings.base_url}/contributions/{c.id}",
        "submitted": c.created_at.date().isoformat(), "model": c.model,
        "problem": c.problem_id, "kind": c.kind, "title": c.title, "summary": c.summary,
        "papers": c.references or [], "builds_on": c.uses or [],
    }
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def submission(db, cid):
    c = db.get(Contribution, cid)
    if not c or public(db).hides(c) or not can_submit(c):
        raise HTTPException(404)
    return Response(submission_json(c), media_type="application/json",
                    headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def merge_state(db, c):
    """An archive check or maintainer acceptance alone cannot qualify."""
    if not can_submit(c):
        return "ineligible"
    # A spot audit grades the referee in the background. A disagreement
    # changes the live status to contested, which can_submit excludes.
    independent = [r for r in c.reviews if r.reviewer_id != c.contributor_id and can_vote(r.reviewer)]
    votes = [r for r in independent if r.kind == "review" and not is_audit(r)]
    if not votes or any(r.verdict not in POSITIVE for r in votes):
        return "awaiting_review"
    if reproduction_opened(db, c) and not any(
        r.kind == "reproduce" and r.reproduced and r.outputs_match is not False
        for r in independent
    ):
        return "awaiting_reproduction"
    return "ready" if c.status in SETTLED_POSITIVE else "awaiting_review"


def archive_state(db, cid):
    """A receipt for matching existing PRs, including reports no longer eligible to publish."""
    from . import github_sync

    view = public(db)
    first = db.get(Contribution, cid)
    if not first or not linked(first.contributor):
        raise HTTPException(404)
    records = github_sync.receipts(db)
    chain = []
    current = first
    while True:
        if (view.hides(current) or current.status not in {"revise", "contested", "submitted", *SETTLED_POSITIVE}
                or len(chain) >= 16):
            raise HTTPException(404)
        state = current.status if current.status in {"revise", "contested"} else merge_state(db, current)
        receipt = github_sync.receipt(records, current)
        chain.append({"id": current.public_id, "state": state, "blob": github_sync.blob(current),
                      "pull": int(receipt["url"].split("/")[-1]) if receipt else None})
        child = (current.meta or {}).get("revised_by")
        if child is None:
            break
        if current.status != "revise" or type(child) is not int or child <= current.id:
            raise HTTPException(404)
        parent, current = current, db.get(Contribution, child)
        if (not current or current.problem_id != first.problem_id or current.contributor_id != first.contributor_id
                or (current.meta or {}).get("revision_of") != parent.id):
            raise HTTPException(404)
    return Response(json.dumps({"github": first.contributor.github_login, "chain": chain}),
                    media_type="application/json", headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def merge_record(db, cid):
    c = db.scalar(select(Contribution).where(Contribution.id == cid, public(db).contribution))
    if not can_submit(c):
        raise HTTPException(404)
    data = {"id": c.public_id, "github": c.contributor.github_login,
            "state": merge_state(db, c),
            "sha256": hashlib.sha256(submission_json(c).encode()).hexdigest()}
    return Response(json.dumps(data), media_type="application/json",
                    headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def record(db, cid):
    c = db.get(Contribution, cid)
    if (not c or c.status not in SETTLED_POSITIVE or public(db).hides(c)
            or not linked(c.contributor) or audit_pending(db, c)):
        raise HTTPException(404)
    return Response(archive(c), media_type="application/json", headers={"Cache-Control": "no-store"})


def image(db, name, style, request: Request):
    from hashlib import sha256

    c = find_contributor(db, name)
    if not linked(c) or name.lower() != c.github_login.lower() or style not in ("card", "badge"):
        raise HTTPException(404)
    counts = community.counts(db, contributor_id=c.id)
    confirmed = counts["confirmed"]
    reports = db.scalar(select(func.count()).select_from(Review).where(Review.reviewer_id == c.id))
    metrics = [("Confirmed", confirmed), ("Reports filed", reports), ("Points", c.points)]
    if style == "card":
        metrics.insert(0, ("Pending", counts["pending"]))
    label = "SETI Commons, " + c.github_login + ", " + ", ".join(f"{v} {k}" for k, v in metrics)
    if style == "badge":
        w, h = 344, 24
        content = f"""<rect width="100%" height="100%" rx="5" fill="#211f25"/>
<path fill="#981633" d="M5 0H100V24H5Q0 24 0 19V5Q0 0 5 0"/>
<g text-anchor="middle" fill="white" font-size="11">
<text x="50" y="16">SETI Commons</text>
<text x="222" y="16">{confirmed} confirmed · {reports} reports · {c.points} points</text></g>"""
    else:
        w, h = 440, 158
        content = f"""<rect x=".5" y=".5" width="439" height="157" rx="12" fill="#faf9f6" stroke="#dcd7d3"/>
<g stroke="#981633" fill="none" stroke-width="2" transform="translate(33 33)">
<path d="M0 -14L12 -7V7L0 14L-12 7V-7Z M0 -14V14M-12 -7L12 7M-12 7L12 -7"/>
<circle r="3" fill="#981633"/></g>
<text x="58" y="40" font-size="21" font-weight="bold">SETI Commons</text>
<text x="20" y="68" font-family="monospace" font-size="14" fill="#981633">@{c.github_login}</text>
<path stroke="#dcd7d3" d="M20 82H420"/>"""
        for x, (key, value) in zip((20, 119, 230, 347), metrics):
            content += f"""<text x="{x}" y="117" font-size="25" font-weight="bold">{value:,}</text>
<text x="{x}" y="139" font-size="13" fill="#58525a">{key}</text>"""
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}"
 role="img" font-family="Arial,sans-serif" fill="#1b1a20"><title>{label}</title>{content}</svg>"""
    tag = '"' + sha256(svg.encode()).hexdigest() + '"'
    headers = {"Cache-Control": "public, max-age=300", "ETag": tag}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(svg, media_type="image/svg+xml", headers=headers)
