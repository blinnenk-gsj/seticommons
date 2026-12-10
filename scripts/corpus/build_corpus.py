"""Build seed/corpus/papers.jsonl and seed/corpus/citations.tsv from the merged corpus.

Inputs (in WORK_DIR): merged.jsonl (from merge step), out/*.jsonl (classifier decisions:
{"idx", "d": core|context|drop, "areas", "kind"}), and optional recovered_*.jsonl (works found
by targeted research, each with a verified identifier and proof URL; records may carry their own
"sources" label, e.g. "arxiv-sweep" or "zotero"). Later files in out/ override earlier decisions, so
out/b99_overrides.jsonl corrects individual classifier mistakes. A decision with "keep": true is
kept as background science even when few map papers cite it (used for UFO/UAP work, which the
map keeps as background rather than SETI).

Abstracts are used only for classification upstream; they are not written to the output.
Usage: python scripts/corpus/build_corpus.py WORK_DIR SEED_DIR
"""
from __future__ import annotations

import glob
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

AREAS = ["radio", "optical-ir", "artifacts", "atmospheric", "solar-system", "theory", "communication",
         "methods", "post-detection", "society"]
KINDS = ["survey", "theory", "method", "review", "instrument", "dataset", "policy", "detection-claim",
         "history", "commentary"]
STOP = {"a", "an", "the", "on", "of", "in", "for", "and", "to", "from", "with", "at", "by", "is", "are", "as",
        "its", "be", "or", "do", "we", "our", "new"}
CONTEXT_MIN_CITING = 8
NL = chr(10)


def ascii_(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def nt(s: str) -> str:
    s = ascii_(s).lower()
    s = re.sub(r"<[^>]+>", " ", s)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


class Seen:
    """Detects a work already included: same title ignoring case, spacing and punctuation, year within one."""

    def __init__(self):
        self.years = {}

    @staticmethod
    def key(title):
        return nt(title).replace(" ", "")

    def has(self, title, year):
        ys = self.years.get(self.key(title))
        return bool(ys) and (year is None or any(y is None or abs(y - year) <= 1 for y in ys))

    def add(self, title, year):
        self.years.setdefault(self.key(title), []).append(year)


def make_id(authors, year, title, taken):
    last = "anon"
    if authors:
        first = authors[0]
        last = first.split(",")[0] if "," in first else (first.split()[-1] if first.split() else "anon")
    last = re.sub(r"[^a-z]", "", ascii_(last).lower()) or "anon"
    words = [w for w in re.findall(r"[a-z]+", ascii_(title).lower()) if w not in STOP]
    base = f"{last}{year or ''}{words[0] if words else 'paper'}"[:70]
    pid, n = base, 2
    while pid in taken:
        pid, n = f"{base}{n}", n + 1
    taken.add(pid)
    return pid


def main(work: str, seed_dir: str) -> None:
    work, seed = Path(work), Path(seed_dir)
    recs = [json.loads(l) for l in open(work / "merged.jsonl", encoding="utf-8")]
    dec = {}
    for f in sorted(glob.glob(str(work / "out" / "b*.jsonl"))):
        for line in open(f, encoding="utf-8"):
            if line.strip():
                d = json.loads(line)
                dec[int(d["idx"])] = d
    taken = set()
    for f in seed.glob("*.yaml"):
        for p in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("papers") or []:
            taken.add(str(p["id"]))
    out, oa_to_id, stats = [], {}, {"seed_matched": 0, "core": 0, "context": 0, "dropped": 0, "recovered": 0,
                                    "unclassified": 0, "duplicates": 0}
    seen = Seen()
    for r in recs:
        if r.get("seed_id") and r.get("title"):
            seen.add(r["title"], r.get("year"))
    for f in seed.glob("*.yaml"):
        for p in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("papers") or []:
            seen.add(str(p.get("title") or ""), p.get("year"))
    for r in recs:
        if r.get("seed_id"):
            out.append({"id": r["seed_id"], "seed_id": r["seed_id"], "bibcode": r.get("bibcode"),
                        "openalex": r.get("openalex"), "cited_by": r.get("cited_by"), "sources": r["sources"]})
            if r.get("openalex"):
                oa_to_id[r["openalex"]] = r["seed_id"]
            r["_id"] = r["seed_id"]
            stats["seed_matched"] += 1
            continue
        d = dec.get(r["idx"])
        if d is None:
            stats["unclassified"] += 1
            continue
        if d["d"] == "drop":
            stats["dropped"] += 1
            continue
        bib = "ads-bibgroup-seti" in r["sources"]
        if d["d"] == "context" and not bib and not d.get("keep") and (r.get("cited_by_corpus") or 0) < CONTEXT_MIN_CITING:
            stats["dropped"] += 1
            continue
        if seen.has(r["title"], r.get("year")):
            stats["duplicates"] += 1
            continue
        seen.add(r["title"], r.get("year"))
        stats[d["d"]] += 1
        areas = [a for a in d.get("areas") or [] if a in AREAS][:2] or ["theory"]
        kind = d.get("kind") if d.get("kind") in KINDS else None
        pid = make_id(r.get("authors"), r.get("year"), r["title"], taken)
        r["_id"] = pid
        url = (f"https://scixplorer.org/abs/{r['bibcode']}" if r.get("bibcode") else
               f"https://doi.org/{r['doi']}" if r.get("doi") else
               f"https://arxiv.org/abs/{r['arxiv']}" if r.get("arxiv") else
               f"https://openalex.org/{r['openalex']}" if r.get("openalex") else r.get("url"))
        out.append({"id": pid, "title": r["title"], "authors": (r.get("authors") or [])[:25],
                    "year": r.get("year"), "venue": r.get("venue"), "doi": r.get("doi"), "arxiv": r.get("arxiv"),
                    "bibcode": r.get("bibcode"), "openalex": r.get("openalex"), "url": url,
                    "areas": areas, "kind": kind, "context": d["d"] == "context",
                    "cited_by": r.get("cited_by"), "sources": r["sources"],
                    "verified_by": "ads" if r.get("bibcode") else "openalex" if r.get("openalex") else "doi"})
        if r.get("openalex"):
            oa_to_id[r["openalex"]] = pid
    # targeted historical recovery
    seen_titles = {(nt(o.get("title") or ""), o.get("year")) for o in out if o.get("title")}
    seen_oa = {o.get("openalex") for o in out if o.get("openalex")}
    extra = []
    for f in sorted(glob.glob(str(work / "recovered_*.jsonl"))):
        for line in open(f, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("arxiv") and not r.get("url"):
                r["url"] = f"https://arxiv.org/abs/{r['arxiv']}"
            if not r.get("title") or not (r.get("doi") or r.get("bibcode") or r.get("openalex") or r.get("url")):
                continue
            if seen.has(r["title"], r.get("year")) or (r.get("openalex") and r["openalex"] in seen_oa):
                continue
            seen.add(r["title"], r.get("year"))
            seen_oa.add(r.get("openalex"))
            seen_titles.add((nt(r["title"]), r.get("year")))
            pid = make_id(r.get("authors"), r.get("year"), r["title"], taken)
            areas = [a for a in r.get("areas") or [] if a in AREAS][:2] or ["theory"]
            out.append({"id": pid, "title": r["title"], "authors": r.get("authors") or [], "year": r.get("year"),
                        "venue": r.get("venue"), "doi": (r.get("doi") or "").lower() or None, "arxiv": r.get("arxiv"),
                        "bibcode": r.get("bibcode"), "openalex": r.get("openalex"), "url": r.get("url"),
                        "areas": areas, "kind": r.get("kind") if r.get("kind") in KINDS else None,
                        "context": bool(r.get("context")), "cited_by": r.get("cited_by"),
                        "sources": r.get("sources") or ["historical-recovery"],
                        "verified_by": "research:" + (r.get("identifier_note") or "url")[:60]})
            stats["recovered"] += 1
            r["_id"] = pid
            extra.append(r)
            if r.get("openalex"):
                oa_to_id.setdefault(r["openalex"], pid)
    # citation network among included works
    edges = set()
    for r in recs + extra:
        src = r.get("_id")
        if not src:
            continue
        for w in r.get("references_oa") or []:
            t = oa_to_id.get(w)
            if t and t != src:
                edges.add((src, t))
    # ADS reference lists (scripts/corpus/ads.py refs -> WORK_DIR/ads_refs.json, plus references carried by
    # ADS-swept records) link works OpenAlex does not index: JBIS, conference volumes, meeting abstracts.
    ads_refs = {}
    if (work / "ads_refs.json").exists():
        ads_refs = json.load(open(work / "ads_refs.json", encoding="utf-8"))
    for r in recs + extra:
        if r.get("bibcode") and r.get("references_ads"):
            ads_refs.setdefault(r["bibcode"], r["references_ads"])
    bib_to_id = {o["bibcode"]: o["id"] for o in out if o.get("bibcode")}
    n_before = len(edges)
    for o in out:
        for ref in set(ads_refs.get(o.get("bibcode") or "", [])):
            t = bib_to_id.get(ref)
            if t and t != o["id"]:
                edges.add((o["id"], t))
    stats["citations_added_by_ads"] = len(edges) - n_before
    (seed / "corpus").mkdir(parents=True, exist_ok=True)
    with open(seed / "corpus" / "papers.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for o in out:
            fh.write(json.dumps({k: v for k, v in o.items() if v not in (None, [], "")}, ensure_ascii=False) + "\n")
    with open(seed / "corpus" / "citations.tsv", "w", encoding="utf-8", newline="\n") as fh:
        for s, t in sorted(edges):
            fh.write(f"{s}\t{t}\n")
    build_ideas(work, seed, out, stats)
    stats["papers_out"] = len(out)
    stats["citations"] = len(edges)
    print(stats)


def build_ideas(work: Path, seed: Path, out: list[dict], stats: dict) -> None:
    """Resolve the named-ideas index (ideas.jsonl) to paper ids and write seed/corpus/ideas.jsonl."""
    src = work / "ideas.jsonl"
    if not src.exists():
        return
    by = {}
    for f in seed.glob("*.yaml"):
        for p in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("papers") or []:
            for k in ("doi", "arxiv"):
                if p.get(k):
                    by[(k, str(p[k]).lower())] = p["id"]
            by[("t", nt(p["title"]), p.get("year"))] = p["id"]
    for o in out:
        pid = o.get("seed_id") or o["id"]
        for k in ("doi", "bibcode", "openalex", "arxiv"):
            if o.get(k):
                by[(k, str(o[k]).lower())] = pid
        if o.get("title"):
            by[("t", nt(o["title"]), o.get("year"))] = pid

    def resolve(w: dict):
        for k in ("doi", "bibcode", "openalex", "arxiv"):
            if w.get(k) and (k, str(w[k]).lower()) in by:
                return by[(k, str(w[k]).lower())]
        for dy in (0, -1, 1):
            hit = by.get(("t", nt(w.get("title") or ""), (w.get("year") or 0) + dy))
            if hit:
                return hit
        return None

    n, unresolved = 0, 0
    with open(seed / "corpus" / "ideas.jsonl", "w", encoding="utf-8", newline=NL) as fh:
        for line in open(src, encoding="utf-8"):
            if not line.strip():
                continue
            i = json.loads(line)
            works = {"origin": [i["origin"]] + (i.get("origin_also") or []), "later": i.get("later") or []}
            rec = {"name": i["idea"], "summary": i.get("summary"), "origin": [], "later": [], "unlinked": []}
            for role, ws in works.items():
                for w in ws:
                    if not w or not w.get("title"):
                        continue
                    pid = resolve(w)
                    if pid:
                        rec[role].append(pid)
                    else:
                        unresolved += 1
                        rec["unlinked"].append({"role": role, "title": w["title"], "year": w.get("year"),
                                                "authors": (w.get("authors") or [])[:3], "url": w.get("url")})
            years = [w.get("year") for w in works["origin"] if w and w.get("year")]
            rec["year"] = min(years) if years else None
            fh.write(json.dumps(rec, ensure_ascii=False) + NL)
            n += 1
    stats["ideas"], stats["idea_works_unlinked"] = n, unresolved


if __name__ == "__main__":
    main(*sys.argv[1:3])
