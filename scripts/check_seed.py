"""Validate seed YAML. With --resolve, also check every DOI/arXiv id against Crossref/arXiv.

  python scripts/check_seed.py [--resolve] [--json report.json]
Exit status 1 on structural errors (not on resolver mismatches, which are reported for a human).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openseti.models import AREAS, DIFFICULTIES, PAPER_KINDS, PROBLEM_KINDS, RELATION_TYPES  # noqa: E402
from openseti.seed import load_files  # noqa: E402
from openseti.text import norm_arxiv, norm_doi  # noqa: E402

# Fields seed.seed merges from every copy of a paper listed twice (areas are unioned, each copy's relations are
# added); every other field is taken from the first copy, so a different value in a later copy is lost.
MERGED_FIELDS = {"areas", "relations"}


def corpus_records(corpus_dir: Path, seed_ids: set[str], seed_papers: list[dict]) -> dict[str, dict]:
    """Paper records seed.seed_corpus creates from corpus/papers.jsonl, mirroring its rules: a record whose
    seed_id or id is already a seed paper, or whose DOI or arXiv id matches an earlier paper, adds identifiers to
    that paper and creates no row of its own."""
    pfile = corpus_dir / "papers.jsonl"
    if not pfile.exists():
        return {}
    by_ident = set()
    for p in seed_papers:
        doi, arxiv = norm_doi(p.get("doi")), norm_arxiv(str(p["arxiv"]) if p.get("arxiv") else None)
        by_ident |= {x for x in ("doi:" + doi if doi else None, "arxiv:" + arxiv if arxiv else None) if x}
    out: dict[str, dict] = {}
    for line in pfile.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        pid = d.get("seed_id") or d["id"]
        if pid in seed_ids or pid in out or d["id"] in seed_ids or d["id"] in out:
            continue
        doi, arxiv = norm_doi(d.get("doi")), norm_arxiv(d.get("arxiv"))
        idents = {x for x in ("doi:" + doi if doi else None, "arxiv:" + arxiv if arxiv else None) if x}
        if idents & by_ident:
            continue
        out[d["id"]] = d
        by_ident |= idents
    return out


def check_edition(docs: dict, problems: dict, audits: set, papers: dict, errors: list[str]) -> None:
    """Check linked editorial records. Each collection is optional in small local seeds."""
    from openseti.studies import STAGES

    known = set(problems) | audits

    def records(where, value) -> list[dict]:
        if value is None:
            return []
        if not isinstance(value, list) or any(not isinstance(r, dict) for r in value):
            errors.append(f"{where}: expected a list of mappings")
            return []
        return value

    def mapping(where, value) -> dict:
        if value is None:
            return {}
        if not isinstance(value, dict):
            errors.append(f"{where}: expected a mapping")
            return {}
        return value

    def cited(where: str, row: dict) -> set[str]:
        refs = set(re.findall(r"\[\[([^\[\]]+)\]\]", str(row)))
        for pid in sorted(refs - papers.keys()):
            errors.append(f"{where}: inline citation {pid} does not resolve")
        return refs

    def ids(where: str, items: list, valid) -> set[str]:
        seen = set()
        if not isinstance(items, list):
            errors.append(f"{where}: expected a list of ids")
            return seen
        for pid in items:
            if not isinstance(pid, str) or not pid:
                errors.append(f"{where}: missing or malformed id")
                continue
            if pid in seen:
                errors.append(f"{where}: duplicate id {pid}")
            elif pid not in valid:
                errors.append(f"{where}: unknown id {pid}")
            seen.add(pid)
        return seen

    def need(where: str, row: dict, keys: tuple[str, ...]) -> None:
        for key in keys:
            if not isinstance(row.get(key), str) or not row[key].strip():
                errors.append(f"{where}: missing {key}")

    def score(where, line, value):
        if not isinstance(line, str) or not line.strip() or len(line) > 400 or "\n" in line.strip():
            errors.append(f"{where}: expected one completion line of at most 400 characters")
        if type(value) is not int or not 1 <= value <= 100:
            errors.append(f"{where}: score must be an integer in 1..100")

    conditions, scores = {}, {}
    has_conditions = any(f.startswith("done_when") for f in docs)
    for filename, doc in docs.items():
        if not filename.startswith("done_when"):
            continue
        for pid, row in mapping(filename, doc.get("done_when")).items():
            where = f"{filename}:{pid}"
            if pid in conditions:
                errors.append(f"{where}: duplicate finish condition (also in {conditions[pid]})")
            conditions[pid] = filename
            if pid not in known:
                errors.append(f"{where}: no active question or audit")
            if not isinstance(row, dict):
                errors.append(f"{where}: expected a mapping with line and score")
                continue
            score(where, row.get("line"), row.get("score"))
            if type(row.get("score")) is int:
                scores[pid] = row["score"]
    if has_conditions:
        for pid in sorted(known - conditions.keys()):
            errors.append(f"{pid}: missing finish condition")
    for pid, row in problems.items():
        where = f"{row['_file']}:{pid}"
        need(where, row, ("title",))
        refs = row.get("references") or []
        if has_conditions and not refs:
            errors.append(f"{where}: no references")
        for ref in sorted(cited(where, row) - set(refs)):
            errors.append(f"{where}: inline citation {ref} missing from references")
    for row in records("target_families.yaml", docs.get("target_families.yaml", {}).get("families")):
        where = f"target_families.yaml:{row.get('id')}"
        score(where, row.get("done_when"), row.get("score"))
        parent = problems.get(row.get("parent"))
        if not parent:
            errors.append(f"{where}: unknown parent {row.get('parent')}")
            continue
        refs = row.get("references") or parent.get("references") or []
        declared = ids(where, refs, papers)
        for ref in sorted(cited(where, row) - declared):
            errors.append(f"{where}: inline citation {ref} missing from inherited references")

    channels = {}
    for c in records("channels.yaml", docs.get("channels.yaml", {}).get("channels")):
        key = c.get("id")
        where = f"channels.yaml:{key}"
        need(where, c, ("id",))
        if key in channels:
            errors.append(f"{where}: duplicate channel")
        questions = records(f"{where}:questions", c.get("questions"))
        channels[key] = ids(where, [q.get("id") for q in questions], known)
        ids(f"{where}:next_moves", c.get("next_moves") or [], channels[key])
        cited(where, c)

    milestones, grand_ids, numbers = set(), set(), set()
    grand = records("millennium.yaml", docs.get("millennium.yaml", {}).get("millennium"))
    for m in grand:
        where = f"millennium.yaml:{m.get('id')}"
        need(where, m, ("id", "title", "question", "why", "state"))
        if m.get("id") in grand_ids or m.get("number") in numbers:
            errors.append(f"{where}: duplicate grand question id or number")
        grand_ids.add(m.get("id"))
        numbers.add(m.get("number"))
        declared = ids(f"{where}:references", m.get("references") or [], papers)
        milestones.update(ids(f"{where}:milestones", m.get("milestones") or [], known))
        for ref in sorted(cited(where, m) - declared):
            errors.append(f"{where}: inline citation {ref} missing from references")
        benchmarks = records(f"{where}:scoreboard", m.get("scoreboard"))
        if not benchmarks or not m.get("milestones") or not m.get("resolution"):
            errors.append(f"{where}: expected benchmarks, milestones and resolution criteria")
        for row in benchmarks:
            need(where, row, ("measure", "best_now", "ref", "next"))
            if row.get("ref") not in papers:
                errors.append(f"{where}: unresolved benchmark source {row.get('ref')}")
            elif row.get("ref") not in declared:
                errors.append(f"{where}: benchmark source {row.get('ref')} missing from references")

    used_steps, used_channels = set(), set()
    for c in records("studies.yaml", docs.get("studies.yaml", {}).get("studies")):
        key = c.get("channel")
        where = f"studies.yaml:{key}"
        need(where, c, ("name", "headline", "summary", "open"))
        if key in used_channels or key not in channels:
            errors.append(f"{where}: duplicate or unknown study channel")
        used_channels.add(key)
        steps = records(f"{where}:steps", c.get("steps"))
        if [step.get("stage") for step in steps] != list(STAGES):
            errors.append(f"{where}: expected stages {', '.join(STAGES)} in order")
        reading = records(f"{where}:reading", c.get("reading"))
        refs = [r.get("id") for r in reading]
        declared = ids(f"{where}:reading", refs, papers)
        if len(declared) < 2:
            errors.append(f"{where}: a comparison needs at least two sources")
        for ref in sorted(cited(where, c) - declared):
            errors.append(f"{where}: inline citation {ref} missing from reading")
        for row in reading:
            need(f"{where}:{row.get('id')}", row, ("role", "why"))
        previous_score = 0
        for step in steps:
            pid = step.get("id")
            loc = f"{where}:{pid}"
            need(loc, step, ("label",))
            if pid in used_steps or pid not in problems or pid not in channels.get(key, []):
                errors.append(f"{loc}: duplicate step or missing question in channel")
                continue
            used_steps.add(pid)
            if grand and pid not in milestones:
                errors.append(f"{loc}: not linked to any grand question")
            p = problems[pid]
            if pid not in conditions or not p.get("deliverables"):
                errors.append(f"{loc}: missing deliverable or finish condition")
            if pid in scores:
                if scores[pid] <= previous_score:
                    errors.append(f"{loc}: scores must increase through the study")
                previous_score = scores[pid]
            ids(loc, refs, p.get("references") or [])
            if step.get("stage") == "evidence" and len(cited(loc, p) & declared) < 2:
                errors.append(f"{loc}: compare at least two listed sources in the brief")
            if step.get("stage") == "search" and not p.get("data_resources"):
                errors.append(f"{loc}: missing data resources for the search")

    review = docs.get("library_review.yaml", {})
    versions = mapping("library_review.yaml:open_versions", review.get("open_versions"))
    kinds = mapping("library_review.yaml:kinds", review.get("kinds"))
    notes = mapping("library_review.yaml:notes", review.get("notes"))
    ids("library_review.yaml:supporting", review.get("supporting") or [], papers)
    for field, rows in (("open_versions", versions), ("kinds", kinds), ("notes", notes)):
        ids(f"library_review.yaml:{field}", list(rows), papers)
    for pid, kind in kinds.items():
        if kind not in PAPER_KINDS:
            errors.append(f"library_review.yaml:{pid}: bad kind {kind}")
    arxiv_ids = {norm_arxiv(str(p["arxiv"])): pid for pid, p in papers.items() if p.get("arxiv")}
    for pid, data in versions.items():
        where = f"library_review.yaml:{pid}"
        row = mapping(where, data)
        p = papers.get(pid, {})
        doi = norm_doi(str(row.get("doi") or ""))
        arxiv = norm_arxiv(str(row.get("arxiv") or ""))
        if not doi or doi != norm_doi(p.get("doi")):
            errors.append(f"{where}: DOI does not match the catalogue")
        if not arxiv or not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})", arxiv):
            errors.append(f"{where}: malformed arXiv identifier")
        elif arxiv_ids.get(arxiv, pid) != pid or (p.get("arxiv") and norm_arxiv(str(p["arxiv"])) != arxiv):
            errors.append(f"{where}: arXiv identifier conflicts with an existing record")
        else:
            arxiv_ids[arxiv] = pid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "seed"))
    ap.add_argument("--resolve", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    docs = {}
    errors, warnings = [], []
    try:
        data = load_files(Path(args.dir), documents=docs)
    except ValueError as exc:
        print("ERROR", exc)
        if args.json:
            Path(args.json).write_text(json.dumps({"errors": [str(exc)], "warnings": [], "resolved": []}))
        return 1
    ids: dict[str, str] = {}
    first: dict[str, dict] = {}
    dup_same = 0
    idents: dict[str, str] = {}
    # Postgres rejects text longer than its column (SQLite accepts it), so lengths are checked here.
    from sqlalchemy import String

    from openseti.models import Paper, Problem

    def too_long(model, rec, where, extra=None):
        vals = {**rec, **(extra or {})}
        for c in model.__table__.columns:
            n = c.type.length if isinstance(c.type, String) else None
            v = vals.get(c.key)
            if n and isinstance(v, str) and len(v) > n:
                errors.append(f"{where}: {c.key} is {len(v)} characters; the column holds {n}")
    for p in data["papers"]:
        too_long(Paper, p, f"paper {p.get('id')}", {"verified_by": "seed:" + str(p.get("verified") or "unspecified")})
    for pr in data["problems"]:
        too_long(Problem, pr, f"problem {pr.get('id')}")
    for p in data["papers"]:
        pid = p.get("id")
        where = f"{p.get('_file')}:{pid}"
        if not pid or not p.get("title"):
            errors.append(f"{where}: paper needs id and title")
            continue
        if pid in ids:
            # A later copy that repeats the first, or only leaves fields out, loses nothing: counted, not warned.
            lost = sorted(k for k, v in p.items() if k != "_file" and k not in MERGED_FIELDS
                          and v not in (None, "", [], {}) and v != first[pid].get(k))
            if lost:
                warnings.append(f"{where}: duplicate id (also in {ids[pid]}); first wins, so this copy's "
                                f"{', '.join(lost)} {'is' if len(lost) == 1 else 'are'} dropped")
            else:
                dup_same += 1
        ids.setdefault(pid, p["_file"])
        first.setdefault(pid, p)
        for k in ("doi", "arxiv"):
            v = p.get(k)
            if v:
                key = f"{k}:{str(v).lower()}"
                if key in idents and idents[key] != pid:
                    warnings.append(f"{where}: same {k} as {idents[key]} (merged at load)")
                idents.setdefault(key, pid)
        if not (p.get("doi") or p.get("arxiv") or p.get("url")):
            errors.append(f"{where}: no doi, arxiv or url")
        bad_areas = [a for a in p.get("areas") or [] if a not in AREAS]
        if bad_areas or not p.get("areas"):
            errors.append(f"{where}: bad areas {bad_areas or p.get('areas')}")
        if p.get("kind") not in PAPER_KINDS:
            errors.append(f"{where}: bad kind {p.get('kind')}")
        if not isinstance(p.get("year"), int):
            warnings.append(f"{where}: year missing")
        for r in p.get("relations") or []:
            if r.get("type") not in RELATION_TYPES:
                errors.append(f"{where}: bad relation type {r.get('type')}")
    all_ids = set(ids)
    # Papers seeding can link to: the seed YAML's and those corpus/papers.jsonl adds (seed.seed_corpus). Problem
    # references, relation targets and audit targets are resolved against both.
    imported = corpus_records(Path(args.dir) / "corpus", all_ids,
                              [p for p in data["papers"] if p.get("id") and p.get("title")])
    known = all_ids | imported.keys()
    for p in data["papers"]:
        for r in p.get("relations") or []:
            if r.get("target") not in known:
                warnings.append(f"{p.get('_file')}:{p.get('id')}: relation target {r.get('target')} not in seed "
                                "or corpus (dropped)")
    pids = set()
    for pr in data["problems"]:
        where = f"{pr.get('_file')}:{pr.get('id')}"
        if not pr.get("id"):
            errors.append(f"{where}: missing problem id")
            continue
        if pr.get("id") in pids:
            errors.append(f"{where}: duplicate problem id")
        pids.add(pr.get("id"))
        if pr.get("area") not in AREAS:
            errors.append(f"{where}: bad area {pr.get('area')}")
        if pr.get("kind") not in PROBLEM_KINDS:
            errors.append(f"{where}: bad kind {pr.get('kind')}")
        if pr.get("difficulty") not in DIFFICULTIES:
            warnings.append(f"{where}: difficulty {pr.get('difficulty')} -> intermediate")
        if not pr.get("acceptance_criteria"):
            errors.append(f"{where}: no acceptance criteria")
        if len(str(pr.get("statement") or "")) < 80:
            errors.append(f"{where}: statement too short")
        for r in pr.get("references") or []:
            if r not in known:
                # Preserve warning-only checks for exploratory fragments, fail a full release.
                report = errors if "studies.yaml" in docs else warnings
                report.append(f"{where}: reference {r} not in seed or corpus (dropped)")
    for au in data["audits"]:
        where = f"{au.get('_file')}:{au.get('id')}"
        if not au.get("id"):
            errors.append(f"{where}: missing audit id")
            continue
        if au.get("id") in pids:
            errors.append(f"{where}: duplicate id")
        pids.add(au.get("id"))
        if au.get("target") not in known:
            errors.append(f"{where}: target {au.get('target')} not in seed or corpus")
        if not au.get("acceptance_criteria") or not au.get("claims_to_check"):
            errors.append(f"{where}: needs claims_to_check and acceptance_criteria")

    check_edition(docs, {p["id"]: p for p in data["problems"] if p.get("id")},
                  {a["id"] for a in data["audits"] if a.get("id")}, {**first, **imported}, errors)

    from openseti.seed import load_retired
    for d in load_retired(Path(args.dir)):
        where = f"retired.yaml:{d['id']}"
        if d["id"] in pids:
            errors.append(f"{where}: retired id is still a problem in the seed")
        if d.get("merged_into") and d["merged_into"] not in pids:
            errors.append(f"{where}: merged_into {d['merged_into']} is not a seed problem")

    resolved = []
    if args.resolve:
        from openseti import config, resolver
        config.settings.resolver_enabled = True

        def chk(p):
            st, meta = resolver.check(p.get("doi"), str(p["arxiv"]) if p.get("arxiv") else None, p["title"])
            return {"id": p["id"], "file": p["_file"], "status": st, "title": p["title"],
                    "found_title": (meta or {}).get("title"), "found_year": (meta or {}).get("year"),
                    "year": p.get("year"), "via": (meta or {}).get("via")}

        todo = [p for p in data["papers"] if p.get("id") and p.get("title") and (p.get("doi") or p.get("arxiv"))]
        with ThreadPoolExecutor(4) as ex:
            resolved = list(ex.map(chk, todo))
        for r in resolved:
            if r["status"] != "confirmed":
                warnings.append(f"RESOLVE {r['status']}: {r['file']}:{r['id']} '{r['title'][:70]}' -> '{(r['found_title'] or '')[:70]}'")
            elif r["year"] and r["found_year"] and abs(r["year"] - r["found_year"]) > 1:
                warnings.append(f"RESOLVE year: {r['id']} seed {r['year']} vs {r['found_year']}")

    counts = {k: len(v) for k, v in data.items()}
    print("counts:", counts, "unique papers:", len(all_ids), "corpus papers:", len(known - all_ids))
    if dup_same:
        print(f"INFO  {dup_same} paper(s) listed again in another file with nothing new beyond areas and relations "
              "(merged at load)")
    if resolved:
        from collections import Counter
        print("resolver:", dict(Counter(r["status"] for r in resolved)))
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    if args.json:
        Path(args.json).write_text(json.dumps({"errors": errors, "warnings": warnings, "resolved": resolved}, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
