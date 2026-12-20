"""A public, internally consistent export. Never serialise ORM rows or raw answer/metadata JSON.

A contribution can be withheld through its question, a revision, a follow-up or a search.
Apply the same visibility decisions to the single-table endpoints and to the nightly export.
"""
from __future__ import annotations

import json
import re
from io import BytesIO
from itertools import islice
from collections import Counter, defaultdict
from ipaddress import ip_address
from urllib.parse import quote, unquote, urlsplit

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from . import config
from .contracts import STATUS_TEXT
from .licensing import ADS_WITHHELD, NOTE, ads_only
from .models import (
    Contribution, Contributor, Note, Paper, PaperRelation, Problem, Review, Search, Setting, Unit, Unresolved, utcnow,
)
from .text import slugify
from .vetting import reported_candidates

SCHEMA = "seti-commons-public-v1"
TABLES = ("papers", "relations", "problems", "contributions", "notes")
VERIFICATION = ("seed", "maintainer", "consensus", "import", "ads", "ads+crossref", "doi", "arxiv", "openalex",
                "research", "crossref")
SOURCES = ("ads", "ads-bibgroup-seti", "ads-sweep", "openalex", "openalex-snowball", "openalex-citation-closure",
           "openalex-search", "historical-recovery", "arxiv", "arxiv-sweep", "zotero", "crossref")
QUESTIONS = ("proposed", "open", "resolved", "closed")
RESULTS = ("submitted", "reviewed", "reproduced", "accepted", "revise", "not-reproduced", "contested")
PARAMETERS = ("regime", "freq_min_ghz", "freq_max_ghz", "wavelength_nm", "wavelength_min_nm", "wavelength_max_nm",
              "n_targets", "target_type", "signal_type", "sensitivity", "instrument", "data_public")

# Keep public data links (including archive queries). Drop common credentials, signed links
# and account-management URLs even when pasted into public Markdown or a review.
_SECRET = re.compile(r"\b(?:osk_|ose_|seticommons-link-|github_pat_|gh[opusr]_)[A-Za-z0-9_-]{12,}")
_PRIVATE_LINK = re.compile(
    r"(?:[?&#](?:access_token|token|auth|api[-_]?key|key|password|secret|signature|sig|x-amz-[\w-]+|"
    r"x-goog-[\w-]+)=|/profile/edit\?|/auth/github/)", re.I)
_LINK = re.compile(r"""https?://[^\s<>"'`]+""", re.I)


def _url(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None
                or parsed.hostname == "localhost" or parsed.hostname.endswith((".internal", ".local", ".localhost"))
                or "\\" in value
                or _SECRET.search(unquote(value)) or _PRIVATE_LINK.search(unquote(value))):
            return None
    except ValueError:
        return None
    try:
        if not ip_address(parsed.hostname).is_global:
            return None
    except ValueError:
        pass  # a hostname, not an IP literal
    return value


def _text(value):
    if not isinstance(value, str):
        return None
    if "://" in value:
        value = _LINK.sub(lambda m: _url(m[0]) or "[link withheld]", value)
    return _SECRET.sub("[credential withheld]", value)


def _strings(values, clean=_text):
    return [s for v in values or [] if isinstance(v, str) and (s := clean(v))]


def _fields(row, names):
    """Only documented scalars. JSON fields may also contain internal state or arbitrary client input."""
    return {k: _text(v) if isinstance(v, str) else v for k, v in row.items()
            if k in names and (v is None or isinstance(v, (str, int, float, bool)))}


def _records(rows, names):
    return [_fields(r, names) for r in rows or [] if isinstance(r, dict)]


def _iso(dt):
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _paper(p, names):
    # Keep the identifiers and project annotations. Source quotations and citation counts
    # are outside the bulk licence. Do not include free-form internal verification notes.
    via = (p.verified_by or "").partition(":")[0].lower()
    url = p.url or (f"https://arxiv.org/abs/{p.arxiv}" if p.arxiv else f"https://doi.org/{p.doi}" if p.doi else None)
    row = {
        "id": p.id, "title": _text(p.title), "authors": _strings(p.authors), "year": p.year, "venue": _text(p.venue),
        "doi": p.doi, "arxiv": p.arxiv, "url": _url(url), "status": p.status, "areas": _strings(p.areas),
        "kind": p.kind, "summary": _text(p.summary), "gaps": _text(p.gaps), "fields_confirmed": p.fields_confirmed,
        "key_claims": _records(p.key_claims, ("type", "text")),
        "search_parameters": _fields(p.search_parameters, PARAMETERS) if p.search_parameters else None,
        "bibcode": p.bibcode, "openalex": p.openalex, "context": p.context,
        "verified_by": via if via in VERIFICATION else None,
        "fields_source": p.fields_source if p.fields_source in ("seed", "consensus", "import", "contributor") else None,
        "sources": [s for s in _strings(p.sources) if s in SOURCES], "added_by": names.get(p.added_by_id),
    }
    if ads_only(p) or (via.startswith("ads") and not (p.openalex or p.doi or p.arxiv)):
        for key in ADS_WITHHELD:
            row.pop(key, None)
        row["withheld"] = NOTE
        row["url"] = f"https://ui.adsabs.harvard.edu/abs/{quote(p.bibcode, safe='')}/abstract" if p.bibcode else None
    return row


def _relations(db, papers, names):
    stmt = select(PaperRelation.source_id, PaperRelation.target_id, PaperRelation.type, PaperRelation.note,
                  PaperRelation.added_by_id).where(PaperRelation.status == "accepted").order_by(PaperRelation.id)
    for r in db.execute(stmt.execution_options(yield_per=512)):
        if (r.source_id not in papers or r.target_id not in papers
                or (r.added_by_id is not None and r.added_by_id not in names)):
            continue
        # seed.py tagged the entire combined OpenAlex/ADS citation file "openalex".
        # The original source of an individual imported edge cannot be inferred.
        imported = r.type == "cites" and r.note == "openalex" and r.added_by_id is None
        yield {"source": r.source_id, "target": r.target_id, "type": r.type,
                     "note": None if imported else _text(r.note), "added_by": names.get(r.added_by_id),
                     "provenance": "imported-corpus" if imported else "community" if r.added_by_id else "project"}


def _visible(db, papers, names):
    """Follow explicit dependencies to a fixed point, including generated questions that copy source text."""
    questions = {p.id: p.parent_id for p in db.execute(select(
        Problem.id, Problem.parent_id, Problem.proposed_by_id, Problem.target_paper_id, Problem.resolution,
    ).where(Problem.status.in_(QUESTIONS)))
        if (p.proposed_by_id is None or p.proposed_by_id in names)
        and (not p.target_paper_id or p.target_paper_id in papers)
        and not (p.resolution or "").startswith("Withdrawn.")}
    contributions, depends, concepts = {}, {}, {}
    hold = db.scalar(select(Setting.value).where(Setting.key == "candidate_hold")) is True
    for c in db.execute(select(Contribution.id, Contribution.status, Contribution.kind, Contribution.meta,
                               Contribution.problem_id, Contribution.contributor_id, Contribution.uses)):
        meta = c.meta or {}
        if c.kind == "concept" and meta.get("test") and meta.get("title"):
            concepts["test-" + slugify(meta["title"], 70)] = c.id
        if c.status not in RESULTS or c.contributor_id not in names:
            continue
        if hold and meta.get("candidates"):
            # The report's own text may include coordinates before a follow-up is created.
            verdicts = meta.get("candidate_verdicts") or {}
            if any(not verdicts.get(str(i)) for i in range(len(meta["candidates"]))):
                continue
        contributions[c.id] = c.problem_id
        depends[c.id] = list(c.uses or []) + ([meta["revision_of"]] if meta.get("revision_of") else [])
    searches = db.execute(select(Search.id, Search.problem_id, Search.concept_id, Search.status)).all()
    from .models import Investigation
    lead_sources = dict(db.execute(select(Investigation.problem_id, Investigation.sources)).all())
    followups = db.execute(select(Unresolved.contribution_id, Unresolved.search_id, Unresolved.problem_id,
                                  Unresolved.followup_id).where(Unresolved.followup_id.is_not(None))).all()
    while True:
        before = len(questions), len(contributions)
        for pid, parent in list(questions.items()):
            if ((parent and parent not in questions) or (pid in concepts and concepts[pid] not in contributions)
                    or any(cid not in contributions for cid in lead_sources.get(pid, []))):
                questions.pop(pid)
        for cid, pid in list(contributions.items()):
            if pid not in questions or any(d not in contributions for d in depends[cid]):
                contributions.pop(cid)
        public_searches = {s.id: s.status for s in searches
                           if s.status in ("running", "complete", "synthesized")
                           and (not s.problem_id or s.problem_id in questions)
                           and (not s.concept_id or s.concept_id in contributions)}
        for s in searches:
            if public_searches.get(s.id) not in ("complete", "synthesized"):
                questions.pop(f"synthesis-{s.id}"[:100], None)
        for f in followups:
            if ((f.contribution_id and f.contribution_id not in contributions)
                    or (f.problem_id and f.problem_id not in questions)
                    or (f.search_id and public_searches.get(f.search_id) not in ("complete", "synthesized"))):
                questions.pop(f.followup_id, None)
            if f.followup_id not in questions:
                contributions.pop(f.contribution_id, None)
                if f.search_id:
                    questions.pop(f"synthesis-{f.search_id}"[:100], None)
        if before == (len(questions), len(contributions)):
            return questions, contributions, public_searches


def _references(refs, papers):
    return [r for r in refs or [] if isinstance(r, str) and r in papers]


def _problems(db, papers, names, questions, contributions):
    from .models import Investigation
    leads = {row.problem_id: row for row in db.scalars(select(Investigation))}
    counts = Counter(contributions.values())
    stmt = select(Problem).where(Problem.status.in_(QUESTIONS)).order_by(Problem.id)
    for p in db.scalars(stmt.execution_options(yield_per=64)):
        if p.id not in questions:
            continue
        resources = []
        for item in p.data_resources or []:
            if isinstance(item, dict) and (url := _url(item.get("url"))):
                resources.append({**_fields(item, ("name", "version", "volume_gb")), "url": url})
        rid = p.resolved_by_contribution_id
        yield {
            "id": p.id, "title": _text(p.title), "area": p.area, "kind": p.kind, "difficulty": p.difficulty,
            "status": p.status, "contract": p.contract, "tags": _strings(p.tags), "parent": p.parent_id,
            **({"investigation": {"mode": leads[p.id].mode, "sources": leads[p.id].sources,
                                  "checkpoint": {k: _text(v) for k, v in leads[p.id].snapshot.items()}}}
               if p.id in leads else {}),
            "done_when": _text(p.done_when), "score": p.score, "contributions": counts[p.id],
            "url": f"{config.settings.base_url}/problems/{p.id}", "proposed_by": names.get(p.proposed_by_id),
            "statement": _text(p.statement), "background": _text(p.background),
            "acceptance_criteria": _strings(p.acceptance_criteria), "deliverables": _strings(p.deliverables),
            "references": _references(p.references, papers), "data_resources": resources,
            "target_paper": p.target_paper_id, "resolved_by": rid if rid in contributions else None,
            "resolution": _text(p.resolution) if not rid or rid in contributions else None,
        }


def _review(r, papers, names):
    # Machine descriptions and log URLs can contain local paths, login names or signed URLs.
    checks = r.checks or {}
    public = _fields(checks, ("audit", "read_fully", "references_checked"))
    if "criteria_met" in checks:
        public["criteria_met"] = [b for b in checks["criteria_met"] if isinstance(b, bool)]
    if "references_read" in checks:
        public["references_read"] = [item for item in _records(checks["references_read"], ("id", "depth"))
                                     if item.get("id") in papers]
    return {
        "kind": r.kind, "verdict": r.verdict, "reviewer": names[r.reviewer_id], "model": _text(r.model),
        "reproduced": r.reproduced, "outputs": _records(r.outputs, ("name", "value")),
        "outputs_match": r.outputs_match, "checks": public, "comments": _text(r.comments),
        "aligned": r.aligned, "at": _iso(r.created_at),
    }


def _citation_check(check, papers):
    if not check:
        return None
    out = _fields(check, ("checked_at", "n", "ok"))
    for key in ("missing", "unverified"):
        out[key] = _references(check.get(key), papers)
        if out[key] != (check.get(key) or []):
            return None  # don't present a truncated check as a successful one
    return out


def _files(files):
    out = []
    for f in files or []:
        if not isinstance(f, dict):
            continue
        sha, name = f.get("sha256"), f.get("name")
        if (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha) and isinstance(name, str)
                and name not in ("", ".", "..") and not re.search(r"[/\\\x00-\x1f]", name) and _text(name) == name):
            out.append({"sha256": sha, "name": name,
                        "url": f"{config.settings.base_url}/files/{sha}/{quote(name, safe='')}"})
    return out


def _contributions(db, papers, names, contributions, searches):
    base = config.settings.base_url
    blind = set(db.scalars(select(Unit.ref).where(Unit.kind.in_(("review", "reproduce")), Unit.status == "open")))
    vetting = {u.get("contribution") for u in db.scalars(select(Unit.payload).where(
        Unit.kind == "vet", Unit.status == "open")) if isinstance(u, dict)}
    reviews = defaultdict(list)
    for r in db.scalars(select(Review).join(Contribution).where(
            Contribution.status.in_(RESULTS), Contribution.status != "submitted").order_by(Review.id)):
        if r.contribution_id in contributions and str(r.contribution_id) not in blind and r.reviewer_id in names:
            reviews[r.contribution_id].append(_review(r, papers, names))
    rows = []
    for c in db.scalars(select(Contribution).where(Contribution.status.in_(RESULTS)).order_by(Contribution.id)):
        if c.id not in contributions:
            continue
        meta = c.meta or {}
        row = {
            "id": c.id, "public_id": c.public_id, "problem": c.problem_id, "kind": c.kind, "title": _text(c.title),
            "summary": _text(c.summary), "status": c.status, "status_text": STATUS_TEXT[c.status],
            "contributor": names[c.contributor_id], "model": _text(c.model), "points": c.points,
            "created_at": _iso(c.created_at), "settled_at": _iso(c.settled_at), "accepted_at": _iso(c.accepted_at),
            "url": f"{base}/contributions/{c.id}", "body": _text(c.body), "code_url": _url(c.code_url),
            "commit": _text(c.commit), "data_urls": _strings(c.data_urls, _url),
            "outputs": _records(c.outputs, ("name", "value", "tolerance")),
            "references": _references(c.references, papers), "audit_outcome": c.audit_outcome,
            "prior_work_url": _url(c.prior_work_url), "uses": c.uses, "revision_of": meta.get("revision_of"),
            "citation_check": _citation_check(c.citation_check, papers), "files": _files(c.files),
            "reviews_count": len(reviews[c.id]), "reviews": reviews[c.id],
        }
        if meta.get("queries"):
            from .archive_queries import FIELDS
            row["queries"] = _records(meta["queries"], (*FIELDS, "query_sha256"))
        if c.status == "submitted" or str(c.id) in blind:
            row["reviews_note"] = "Reports are withheld during independent checks and blind audits."
        sid = meta.get("promoted_search")
        if sid in searches:
            row["search"] = {"id": sid, "url": f"{base}/searches/{sid}", "api": f"{base}/api/v1/searches/{sid}"}
        if meta.get("candidates") and c.id not in vetting:
            row["candidates"] = [
                {**_fields(x, ("id", "ra", "dec", "source_id", "why_unexplained", "verdict", "identified_as", "state")),
                 "checks_done": _strings(x.get("checks_done")), "data_urls": _strings(x.get("data_urls"), _url)}
                for x in reported_candidates(c)]
        rows.append(row)
    return rows


def public_export_bytes(db: Session, what: str) -> bytes:
    """Read all tables from the same database snapshot so concurrent moderation cannot split the result."""
    if what not in (*TABLES, "all"):
        raise HTTPException(404, detail={"error": "not_found", "available": [*TABLES, "all"]})
    if not db.in_transaction():
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        elif dialect == "sqlite":
            conn = db.connection()
            if not conn.connection.driver_connection.in_transaction:  # sqlite legacy transaction mode omits SELECT
                conn.exec_driver_sql("BEGIN")

    names = {c.id: c.public_name for c in db.scalars(select(Contributor).options(
        load_only(Contributor.id, Contributor.github_login, Contributor.handle)).where(Contributor.is_banned.is_(False)))}
    include = TABLES if what == "all" else (what,)
    out = {"schema": SCHEMA, "exported_at": _iso(utcnow()), "license": "CC BY 4.0",
           "license_url": "https://creativecommons.org/licenses/by/4.0/",
           "license_scope": "Project text and data. Third-party papers, archives, linked files and code retain their own terms."}
    papers = set()

    def published_papers():
        study = select(Paper).where(Paper.status == "verified").order_by(Paper.id)
        for p in db.scalars(study.execution_options(yield_per=128)):
            if p.added_by_id is None or p.added_by_id in names:
                papers.add(p.id)
                yield _paper(p, names)

    # Finish each table before querying dependants. Buffer encoded bytes only, so the
    # transaction closes before slow readers drain the response and errors stay atomic.
    buf = BytesIO()
    encode = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode
    if what == "all":
        buf.write(encode(out)[:-1].encode())

    def emit(name, records):
        if what == "all":
            buf.write((',"' + name + '":').encode())
        buf.write(b"[")
        iterator = iter(records)
        sep = b""
        while batch := list(islice(iterator, 128)):
            buf.write(sep)
            buf.write(encode(batch)[1:-1].encode())
            sep = b","
        buf.write(b"]")

    if "papers" in include:
        emit("papers", published_papers())
    else:
        papers.update(pid for pid, author in db.execute(select(Paper.id, Paper.added_by_id)
                      .where(Paper.status == "verified")) if author is None or author in names)
    if "relations" in include:
        emit("relations", _relations(db, papers, names))
    if what not in ("papers", "relations"):
        questions, contributions, searches = _visible(db, papers, names)
        if "problems" in include:
            emit("problems", _problems(db, papers, names, questions, contributions))
        if "contributions" in include:
            emit("contributions", _contributions(db, papers, names, contributions, searches))
        if "notes" in include:
            emit("notes", (
                {"id": n.id, "problem": n.problem_id, "kind": n.kind, "by": names[n.contributor_id],
                 "body": _text(n.body), "at": _iso(n.created_at)}
                for n in db.scalars(select(Note).where(Note.hidden.is_(False)).order_by(Note.id)
                                    .execution_options(yield_per=128))
                if n.problem_id in questions and n.contributor_id in names))
    if what == "all":
        buf.write(b"}")
    return buf.getvalue()


def public_export(db: Session, what: str):
    """Compatibility for Python callers that need a mutable object."""
    return json.loads(public_export_bytes(db, what))
