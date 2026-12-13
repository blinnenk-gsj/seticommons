"""Load seed YAML (papers, problems, audits) into the database.

Inserts missing records, refreshes the text of open seed-owned problems, and closes retired ones."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AREAS, DEFAULT_CONTRACT, DIFFICULTIES, PAPER_KINDS, PROBLEM_KINDS, RELATION_TYPES, Paper, PaperRelation, Problem
from .text import norm_arxiv, norm_doi
from .units import close_problem_units, ensure_discover_units, ensure_extract_unit, ensure_problem_unit

log = logging.getLogger("openseti.seed")


def _md_list(items) -> str:
    return "\n".join(f"- {x}" for x in items or [])


class _SeedLoader(yaml.SafeLoader):
    """Reject duplicate keys before PyYAML silently discards a source, score or finish condition."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode) and key.tag != "tag:yaml.org,2002:merge":
                if key.value in seen:
                    raise ValueError(f"line {key.start_mark.line + 1}: duplicate YAML key {key.value!r}")
                seen.add(key.value)
        return super().construct_mapping(node, deep)


def load_files(seed_dir: Path, *, documents: dict[str, dict] | None = None) -> dict[str, list]:
    """Collect seed records. The offline validator also needs the linking files in the same pass."""
    out: dict[str, list] = {"papers": [], "problems": [], "audits": []}
    for f in sorted(seed_dir.glob("*.yaml")):
        try:
            data = yaml.load(f.read_text(encoding="utf-8"), Loader=_SeedLoader)
        except (ValueError, yaml.YAMLError) as e:
            raise ValueError(f"{f.name}: {e}") from e
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(f"{f.name}: expected a YAML mapping")
        if documents is not None:
            documents[f.name] = data
        for k in out:
            for item in data.get(k) or []:
                if isinstance(item, dict):
                    item["_file"] = f.name
                    out[k].append(item)
    return out


def active_briefs(db: Session) -> set[str]:
    """Preserve a task's text, difficulty and criteria through active work and sealed review."""
    from .models import Contribution, Lease, Unit, utcnow

    now = utcnow()
    held = select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", Lease.status == "active", Lease.expires_at >= now, Lease.hard_deadline >= now)
    pending = select(Contribution.problem_id).where(Contribution.status.in_(("submitted", "contested", "revise")))
    return set(db.scalars(held.union(pending)))


def seed(db: Session, seed_dir: Path) -> dict:
    if not seed_dir.exists():
        return {"papers": 0, "problems": 0, "audits": 0}
    data = load_files(seed_dir)
    protected = active_briefs(db)
    stats = {"papers": 0, "relations": 0, "problems": 0, "audits": 0, "merged": 0, "skipped_refs": 0}
    by_ident: dict[str, str] = {}
    # Keep a single identity index across the curated records, import and cross-references.
    # Otherwise Session.get issues a query per absent record on fresh imports, and per
    # evicted ORM object when seeding an existing catalogue.
    by_id = {p.id: p for p in db.scalars(select(Paper))}
    for p in by_id.values():
        for ident in (p.doi and "doi:" + p.doi.lower(), p.arxiv and "arxiv:" + p.arxiv):
            if ident:
                by_ident[ident] = p.id
    alias: dict[str, str] = {}

    for d in data["papers"]:
        pid = str(d.get("id") or "").strip()
        if not pid or not d.get("title"):
            continue
        doi, arxiv = norm_doi(d.get("doi")), norm_arxiv(str(d["arxiv"]) if d.get("arxiv") else None)
        dup = by_ident.get("doi:" + doi) if doi else None
        dup = dup or (by_ident.get("arxiv:" + arxiv) if arxiv else None)
        existing = by_id.get(pid) or (by_id.get(dup) if dup else None)
        if existing is not None:
            if existing.id != pid:
                alias[pid] = existing.id
            areas = list(dict.fromkeys((existing.areas or []) + [a for a in d.get("areas") or [] if a in AREAS]))
            if areas != existing.areas:
                existing.areas = areas
                stats["merged"] += 1
            continue
        kind = d.get("kind") if d.get("kind") in PAPER_KINDS else None
        sp = d.get("search_parameters") if isinstance(d.get("search_parameters"), dict) else None
        if sp is not None:
            dp = sp.get("data_public")
            sp = {**sp, "data_public": {True: "yes", False: "no"}.get(dp, dp) if isinstance(dp, bool) else (dp or "unknown")}
            wl = sp.get("wavelength_nm")
            m = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", str(wl)) if wl is not None else None
            if m and "wavelength_min_nm" not in sp:
                sp["wavelength_min_nm"], sp["wavelength_max_nm"] = float(m.group(1)), float(m.group(2))
        claims = [c for c in d.get("key_claims") or [] if isinstance(c, dict) and c.get("text")]
        p = Paper(id=pid, title=str(d["title"]).strip(), authors=[str(a) for a in d.get("authors") or []],
                  year=d.get("year") if isinstance(d.get("year"), int) else None,
                  venue=d.get("venue"), doi=doi, arxiv=arxiv, url=d.get("url"),
                  areas=[a for a in d.get("areas") or [] if a in AREAS] or ["methods"], kind=kind,
                  context=d.get("context") is True, summary=d.get("summary"), key_claims=claims,
                  search_parameters=sp,
                  gaps=d.get("gaps"), status="verified", verified_by="seed:" + str(d.get("verified") or "unspecified"),
                  fields_source="seed", fields_confirmed=False)
        db.add(p)
        by_id[pid] = p
        for ident in (doi and "doi:" + doi, arxiv and "arxiv:" + arxiv):
            if ident:
                by_ident[ident] = pid
        stats["papers"] += 1

    db.flush()
    seed_corpus(db, seed_dir / "corpus", by_ident, stats, by_id=by_id)
    review_library(db, seed_dir / "library_review.yaml", by_ident, stats)

    def resolve(ref: str) -> str | None:
        ref = alias.get(ref, ref)
        return ref if ref in by_id else None

    for d in data["papers"]:
        src = resolve(str(d.get("id") or ""))
        if not src:
            continue
        for r in d.get("relations") or []:
            if not isinstance(r, dict):
                continue
            tgt = resolve(str(r.get("target") or ""))
            typ = r.get("type")
            if not tgt or tgt == src or typ not in RELATION_TYPES:
                stats["skipped_refs"] += 1
                continue
            if db.scalar(select(PaperRelation.id).where(PaperRelation.source_id == src, PaperRelation.target_id == tgt,
                                                        PaperRelation.type == typ)):
                continue
            db.add(PaperRelation(source_id=src, target_id=tgt, type=typ, status="accepted"))
            stats["relations"] += 1
    db.flush()

    def refs(lst) -> list[str]:
        out = []
        for r in lst or []:
            rr = resolve(str(r))
            if rr and rr not in out:
                out.append(rr)
            elif not rr:
                stats["skipped_refs"] += 1
        return out

    for d in data["problems"]:
        pid = str(d.get("id") or "").strip()
        if not pid or not d.get("statement"):
            continue
        existing = db.get(Problem, pid)
        if existing is not None:
            if pid not in protected and _refresh_problem(existing, d, refs):
                stats["refreshed"] = stats.get("refreshed", 0) + 1
            continue
        kind = d.get("kind") if d.get("kind") in PROBLEM_KINDS else "theory"
        area = d.get("area") if d.get("area") in AREAS else "theory"
        db.add(Problem(id=pid, title=str(d.get("title") or pid)[:300], area=area, kind=kind,
                       difficulty=d.get("difficulty") if d.get("difficulty") in DIFFICULTIES else "intermediate",
                       contract=DEFAULT_CONTRACT[kind], statement=d["statement"], background=d.get("background"),
                       acceptance_criteria=[str(x) for x in d.get("acceptance_criteria") or []],
                       deliverables=[str(x) for x in d.get("deliverables") or []],
                       references=refs(d.get("references")),
                       data_resources=[x for x in d.get("data_resources") or [] if isinstance(x, dict)],
                       tags=[str(x) for x in d.get("tags") or []], status="open"))
        stats["problems"] += 1

    for d in data["audits"]:
        aid = str(d.get("id") or "").strip()
        target = resolve(str(d.get("target") or ""))
        if not aid or db.get(Problem, aid) is not None or not target:
            continue
        tp = by_id[target]
        statement = "Reproduce or stress-test the following claims of [[{}]]:\n\n{}".format(
            target, _md_list(d.get("claims_to_check")))
        if d.get("suggested_method"):
            statement += "\n\n**Suggested method**\n\n" + str(d["suggested_method"])
        db.add(Problem(id=aid, title=str(d.get("title") or aid)[:300], area=(tp.areas or ["methods"])[0], kind="audit",
                       difficulty=d.get("difficulty") if d.get("difficulty") in DIFFICULTIES else "intermediate",
                       contract="audit", statement=statement,
                       background="**Data and code availability**\n\n" + str(d.get("data_availability") or "Unknown."),
                       acceptance_criteria=[str(x) for x in d.get("acceptance_criteria") or []],
                       deliverables=["An audit-report contribution with code, the reproduced numbers, and an explicit outcome."],
                       references=[target], target_paper_id=target, tags=["audit"], status="open"))
        stats["audits"] += 1
    db.flush()

    from .targets import seed_targets
    seed_targets(db, seed_dir, stats, protected=protected)
    from .surveys import seed_projects
    stats["survey_batches"] = seed_projects(db, seed_dir, protected=protected)
    seed_done_when(db, seed_dir, stats, protected=protected)
    from .pipelines import seed_pipelines
    seed_pipelines(db, seed_dir, stats)
    retire_problems(db, seed_dir, stats)
    from .models import Unit
    db.flush()
    open_units = {u.ref: u for u in db.scalars(select(Unit).where(Unit.kind == "problem", Unit.status == "open"))}
    for p in db.scalars(select(Problem).where(Problem.status == "open")):
        ensure_problem_unit(db, p, existing=open_units)
    have_extract = set(db.scalars(select(Unit.ref).where(Unit.kind == "extract", Unit.status == "open")))
    for p in db.scalars(select(Paper).where(Paper.status == "verified", Paper.fields_confirmed.is_(False))):
        if p.id not in have_extract:
            ensure_extract_unit(db, p)
    ensure_discover_units(db)
    from .programme import ensure_concept_call, ensure_frontier_units
    ensure_concept_call(db)
    stats["frontier_units"] = ensure_frontier_units(db)
    from .tools import ensure_workshop
    ensure_workshop(db)
    from .placement import ensure_place_units
    stats["place_units"] = ensure_place_units(db)
    seed_millennium(db, seed_dir, stats)
    db.commit()
    # On a fresh PostgreSQL catalogue the first queue queries can spend seconds
    # on a plan for empty tables until autovacuum collects statistics.
    if stats.get("corpus_papers", 0) >= 1000 and db.get_bind().dialect.name == "postgresql":
        db.connection().exec_driver_sql("ANALYZE problems, papers, paper_relations, units, ideas")
        db.commit()
    log.info("seed loaded: %s", stats)
    return stats


def review_library(db: Session, path: Path, by_ident: dict[str, str], stats: dict) -> None:
    """Apply reviewed metadata to both fresh imports and existing catalogues without merging records.

    Never overwrite a submitted record, a confirmed extraction, a different DOI or an existing
    preprint identifier. Let any lease or incomplete pair of readings settle before reclassification.
    """
    from .models import Answer, Lease, Unit, utcnow

    if not path.exists():
        return
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    versions = data.get("open_versions") or {}
    supporting = set(data.get("supporting") or [])
    kinds, notes = data.get("kinds") or {}, data.get("notes") or {}
    selected = set(versions) | supporting | set(kinds) | set(notes)
    if not selected:
        return
    db.flush()
    units = select(Unit).where(Unit.ref.in_(selected), Unit.status == "open",
                               Unit.kind.in_(("place", "extract", "frontier")))
    now = utcnow()
    booked = select(Lease.unit_id).where(Lease.status == "active", Lease.expires_at >= now,
                                         Lease.hard_deadline >= now)
    in_review = select(Answer.unit_id)
    busy = set(db.scalars(units.with_only_columns(Unit.ref).where(
        Unit.id.in_(booked) | Unit.id.in_(in_review))))
    affected = set()
    for paper in db.scalars(select(Paper).where(Paper.id.in_(selected), Paper.status == "verified",
                                                 Paper.added_by_id.is_(None))):
        pid = paper.id
        if pid in busy or paper.fields_confirmed:
            continue
        if pid in versions:
            row = versions[pid]
            arxiv = norm_arxiv(str(row["arxiv"]))
            match = norm_doi(row["doi"]) == norm_doi(paper.doi) and paper.doi and arxiv
            if not match or by_ident.get("arxiv:" + arxiv, pid) != pid or paper.arxiv not in (None, "", arxiv):
                stats["version_conflicts"] = stats.get("version_conflicts", 0) + 1
                continue
            if not paper.arxiv:
                paper.arxiv = arxiv
                by_ident["arxiv:" + arxiv] = pid
                stats["open_versions"] = stats.get("open_versions", 0) + 1
        if pid in supporting and not paper.context:
            paper.context = True
            stats["supporting"] = stats.get("supporting", 0) + 1
        if pid in kinds and kinds[pid] in PAPER_KINDS and paper.kind != kinds[pid]:
            paper.kind = kinds[pid]
            stats["recategorised"] = stats.get("recategorised", 0) + 1
        if pid in notes and not paper.summary:
            paper.summary = notes[pid]
        if paper.context or paper.kind == "commentary":
            affected.add(pid)
    if affected:
        for unit in db.scalars(units.where(Unit.ref.in_(affected))):
            unit.status, unit.closed_at = "closed", now
    db.flush()


def seed_corpus(db: Session, corpus_dir: Path, by_ident: dict[str, str], stats: dict,
                *, by_id: dict[str, Paper] | None = None) -> None:
    """Bulk literature: corpus/papers.jsonl (one paper per line) and corpus/citations.tsv
    (citing id, cited id). Records whose seed_id names a curated seed paper only add identifiers."""
    pfile = corpus_dir / "papers.jsonl"
    if not pfile.exists():
        return
    if by_id is None:
        by_id = {p.id: p for p in db.scalars(select(Paper))}
    stats.setdefault("corpus_papers", 0)
    stats.setdefault("citations", 0)
    for line in pfile.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        target = by_id.get(d["seed_id"]) if d.get("seed_id") else None
        target = target or by_id.get(d["id"])
        doi, arxiv = norm_doi(d.get("doi")), norm_arxiv(d.get("arxiv"))
        if target is None:
            dup = (doi and by_ident.get("doi:" + doi)) or (arxiv and by_ident.get("arxiv:" + arxiv))
            target = by_id.get(dup) if dup else None
        if target is not None:
            for k in ("bibcode", "openalex", "cited_by"):
                if d.get(k) is not None and getattr(target, k) in (None, ""):
                    setattr(target, k, d[k])
            sources = list(dict.fromkeys((target.sources or []) + (d.get("sources") or [])))
            if sources != (target.sources or []):
                target.sources = sources
            continue
        kind = d.get("kind") if d.get("kind") in PAPER_KINDS else None
        title = d.get("title") or f"NASA ADS {d.get('bibcode') or d['id']} (details withheld in this copy)"
        paper = Paper(id=d["id"], title=title[:2000], authors=d.get("authors") or [], year=d.get("year"),
                     venue=(d.get("venue") or None) and d["venue"][:300], doi=doi, arxiv=arxiv,
                     bibcode=d.get("bibcode"), openalex=d.get("openalex"), url=d.get("url"),
                     cited_by=d.get("cited_by"), context=bool(d.get("context")), sources=d.get("sources") or [],
                     areas=[a for a in d.get("areas") or [] if a in AREAS] or ["theory"], kind=kind,
                     key_claims=[], status="verified", verified_by=(d.get("verified_by") or "import")[:200],
                     fields_source="import", fields_confirmed=False)
        db.add(paper)
        by_id[paper.id] = paper
        for ident in (doi and "doi:" + doi, arxiv and "arxiv:" + arxiv):
            if ident:
                by_ident[ident] = d["id"]
        stats["corpus_papers"] += 1
    db.flush()
    seed_ideas(db, corpus_dir / "ideas.jsonl", stats)
    cfile = corpus_dir / "citations.tsv"
    if not cfile.exists():
        return
    known = by_id.keys()
    have = {(s, t) for s, t in db.execute(select(PaperRelation.source_id, PaperRelation.target_id)
                                          .where(PaperRelation.type == "cites"))}
    for line in cfile.read_text(encoding="utf-8").splitlines():
        parts = line.split("	")
        if len(parts) != 2:
            continue
        s, t = parts
        if s in known and t in known and s != t and (s, t) not in have:
            db.add(PaperRelation(source_id=s, target_id=t, type="cites", status="accepted", note="openalex"))
            have.add((s, t))
            stats["citations"] += 1
    db.flush()


def seed_ideas(db: Session, path: Path, stats: dict) -> None:
    from .models import Idea
    from .text import slugify
    if not path.exists():
        return
    stats.setdefault("ideas", 0)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        iid = slugify(d["name"], 80)
        if db.get(Idea, iid) is not None:
            continue
        db.add(Idea(id=iid, name=d["name"][:200], summary=d.get("summary"), year=d.get("year"),
                    origin=[p for p in d.get("origin") or [] if db.get(Paper, p)],
                    later=[p for p in d.get("later") or [] if db.get(Paper, p)],
                    unlinked=d.get("unlinked") or []))
        stats["ideas"] += 1
    db.flush()


SEED_FIELDS = ("title", "difficulty", "statement", "background", "acceptance_criteria", "deliverables",
               "references", "data_resources", "tags")


def _refresh_problem(p: Problem, d: dict, refs) -> bool:
    """Seed text is maintained in the YAML: copy edits onto an open, seed-owned problem."""
    if p.status != "open" or p.proposed_by_id is not None or p.kind == "audit":
        return False
    want = dict(title=str(d.get("title") or p.id)[:300],
                difficulty=d.get("difficulty") if d.get("difficulty") in DIFFICULTIES else "intermediate",
                statement=d["statement"], background=d.get("background"),
                acceptance_criteria=[str(x) for x in d.get("acceptance_criteria") or []],
                deliverables=[str(x) for x in d.get("deliverables") or []],
                references=refs(d.get("references")),
                data_resources=[x for x in d.get("data_resources") or [] if isinstance(x, dict)],
                tags=[str(x) for x in d.get("tags") or []])
    changed = False
    for k in SEED_FIELDS:
        if getattr(p, k) != want[k]:
            setattr(p, k, want[k])
            changed = True
    return changed


def seed_done_when(db: Session, seed_dir: Path, stats: dict, *, protected: set[str] | None = None) -> None:
    """One-line finish conditions and difficulty scores (out of 100) from seed/done_when*.yaml."""
    n = 0
    for f in sorted(seed_dir.glob("done_when*.yaml")):
        items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("done_when") or {}
        for pid, d in items.items():
            p = db.get(Problem, str(pid))
            if (p is None or not isinstance(d, dict) or p.status != "open" or p.proposed_by_id is not None
                    or (protected and p.id in protected)):
                continue
            line = str(d.get("line") or "").strip()[:400] or None
            score = d.get("score") if type(d.get("score")) is int and 1 <= d["score"] <= 100 else None
            if (p.done_when, p.score) != (line, score):
                p.done_when, p.score = line, score
                n += 1
    if n:
        stats["done_when"] = n


def load_retired(seed_dir: Path) -> list[dict]:
    f = seed_dir / "retired.yaml"
    if not f.exists():
        return []
    items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("retired") or []
    return [d for d in items if isinstance(d, dict) and d.get("id")]


def retire_problems(db: Session, seed_dir: Path, stats: dict) -> None:
    """seed/retired.yaml: seed problems merged into another or withdrawn. An open one is closed with a pointer."""
    n = 0
    for d in load_retired(seed_dir):
        p = db.get(Problem, str(d["id"]))
        if p is None or p.status != "open":
            continue
        into = str(d.get("merged_into") or "").strip()
        reason = str(d.get("reason") or "").strip()
        p.status = "closed"
        p.resolution = (f"Merged into {into}. " if into else "Withdrawn. ") + reason
        if into:
            p.tags = [*(p.tags or []), "merged"]
        close_problem_units(db, p.id)
        n += 1
    stats["retired"] = n


def seed_millennium(db: Session, seed_dir: Path, stats: dict) -> None:
    """seed/millennium.yaml: the Grand Problems in SETI. Re-seeding updates them in place."""
    from .models import Millennium
    f = seed_dir / "millennium.yaml"
    if not f.exists():
        return
    items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("millennium") or []
    n = 0
    for i, d in enumerate(items, 1):
        mid = str(d.get("id") or "").strip()
        if not mid or not d.get("question"):
            continue
        milestones = [p for p in d.get("milestones") or []
                      if (pp := db.get(Problem, p)) is not None and pp.status not in ("closed", "rejected")]
        refs = [r for r in d.get("references") or [] if db.get(Paper, r) is not None]
        stats["skipped_refs"] = stats.get("skipped_refs", 0) + len(d.get("milestones") or []) - len(milestones) \
            + len(d.get("references") or []) - len(refs)
        fields = dict(number=int(d.get("number") or i), title=str(d.get("title") or mid)[:300], question=d["question"],
                      why=str(d.get("why") or ""), state=str(d.get("state") or ""),
                      resolution=[str(x) for x in d.get("resolution") or []],
                      observables=[str(x) for x in d.get("observables") or []], milestones=milestones,
                      areas=[a for a in d.get("areas") or [] if a in AREAS], references=refs,
                      scoreboard=[{k: str(r.get(k) or "") for k in ("measure", "best_now", "ref", "next")}
                                  | {"ref_ok": db.get(Paper, str(r.get("ref") or "")) is not None}
                                  for r in d.get("scoreboard") or [] if isinstance(r, dict) and r.get("measure")])
        m = db.get(Millennium, mid)
        if m is None:
            db.add(Millennium(id=mid, **fields))
        else:
            for k, v in fields.items():
                setattr(m, k, v)
        n += 1
    keep = {str(d.get("id") or "").strip() for d in items}
    for m in db.scalars(select(Millennium)).all():
        if m.id not in keep:     # dropped or renamed in the file
            db.delete(m)
    stats["millennium"] = n
