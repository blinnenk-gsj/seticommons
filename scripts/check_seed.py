"""Validate seed YAML. With --resolve, also check every DOI/arXiv id against Crossref/arXiv.

  python scripts/check_seed.py [--resolve] [--json report.json]
Exit status 1 on structural errors (not on resolver mismatches, which are reported for a human).
"""
from __future__ import annotations

import argparse
import json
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


def corpus_ids(corpus_dir: Path, seed_ids: set[str], seed_papers: list[dict]) -> set[str]:
    """Ids of the Paper rows seed.seed_corpus creates from corpus/papers.jsonl, mirroring its rules: a record whose
    seed_id or id is already a seed paper, or whose DOI or arXiv id matches an earlier paper, adds identifiers to
    that paper and creates no row of its own."""
    import json
    pfile = corpus_dir / "papers.jsonl"
    if not pfile.exists():
        return set()
    by_ident = set()
    for p in seed_papers:
        doi, arxiv = norm_doi(p.get("doi")), norm_arxiv(str(p["arxiv"]) if p.get("arxiv") else None)
        by_ident |= {x for x in ("doi:" + doi if doi else None, "arxiv:" + arxiv if arxiv else None) if x}
    out: set[str] = set()
    for line in pfile.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if (d.get("seed_id") or d["id"]) in seed_ids | out:
            continue
        doi, arxiv = norm_doi(d.get("doi")), norm_arxiv(d.get("arxiv"))
        idents = {x for x in ("doi:" + doi if doi else None, "arxiv:" + arxiv if arxiv else None) if x}
        if idents & by_ident:
            continue
        out.add(d["id"])
        by_ident |= idents
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "seed"))
    ap.add_argument("--resolve", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    data = load_files(Path(args.dir))
    errors, warnings = [], []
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
    known = all_ids | corpus_ids(Path(args.dir) / "corpus", all_ids,
                                 [p for p in data["papers"] if p.get("id") and p.get("title")])
    for p in data["papers"]:
        for r in p.get("relations") or []:
            if r.get("target") not in known:
                warnings.append(f"{p.get('_file')}:{p.get('id')}: relation target {r.get('target')} not in seed "
                                "or corpus (dropped)")
    pids = set()
    for pr in data["problems"]:
        where = f"{pr.get('_file')}:{pr.get('id')}"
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
                warnings.append(f"{where}: reference {r} not in seed or corpus (dropped)")
    for au in data["audits"]:
        where = f"{au.get('_file')}:{au.get('id')}"
        if au.get("id") in pids:
            errors.append(f"{where}: duplicate id")
        pids.add(au.get("id"))
        if au.get("target") not in known:
            errors.append(f"{where}: target {au.get('target')} not in seed or corpus")
        if not au.get("acceptance_criteria") or not au.get("claims_to_check"):
            errors.append(f"{where}: needs claims_to_check and acceptance_criteria")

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
