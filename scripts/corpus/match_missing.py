"""Find OpenAlex records for corpus works that have only a bibcode or URL.

Steps, cheapest first: arXiv bibcodes -> arXiv DOI; Crossref bibliographic title query -> DOI
(accepted only on a close title match within one year); then OpenAlex title search for the rest,
up to a credit budget. Matched works gain openalex, cited_by and references_oa, so the next
build_corpus run links them into the citation network.

Usage: python scripts/corpus/match_missing.py MERGED.jsonl PAPERS.jsonl CACHE_DIR [MAX_SEARCHES]
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import openalex  # noqa: E402

UA = {"User-Agent": "SETICommons-corpus-builder"}


def nt(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"<[^>]+>", " ", s)).split())


def close(a: str, b: str) -> bool:
    a, b = nt(a), nt(b)
    if not a or not b:
        return False
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.92


def cached_json(url: str, cache: Path) -> dict | None:
    f = cache / ("cr_" + hashlib.sha1(url.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                data = json.loads(r.read().decode())
            f.write_text(json.dumps(data), encoding="utf-8")
            time.sleep(0.25)
            return data
        except Exception:
            time.sleep(2 ** attempt)
    return None


def arxiv_from_bibcode(b: str) -> str | None:
    m = re.match(r"^(\d{4})arXiv(\d{4})(\d{4,5})", b or "")
    if m:
        return f"{m.group(2)}.{m.group(3)}"
    return None


def main(merged: str, papers: str, cache_dir: str, max_searches: str = "300") -> None:
    cache = Path(cache_dir)
    recs = [json.loads(l) for l in open(merged, encoding="utf-8")]
    included = {nt(json.loads(l).get("title") or "") for l in open(papers, encoding="utf-8")}
    todo = [r for r in recs if not r.get("openalex") and (r.get("seed_id") or nt(r["title"]) in included)]
    print(f"{len(todo)} included works without OpenAlex")
    # 1-2: get a DOI (arXiv bibcode or Crossref)
    n_arx = n_cr = 0
    for i, r in enumerate(todo):
        if r.get("doi"):
            continue
        ax = r.get("arxiv") or arxiv_from_bibcode(r.get("bibcode") or "")
        if ax:
            r["_try_doi"] = "10.48550/arxiv." + ax.lower()
            n_arx += 1
            continue
        q = urllib.parse.urlencode({"query.bibliographic": r["title"], "rows": 3,
                                    "select": "DOI,title,issued"})
        data = cached_json("https://api.crossref.org/works?" + q, cache) or {}
        for it in (data.get("message") or {}).get("items") or []:
            t = (it.get("title") or [""])[0]
            y = ((it.get("issued") or {}).get("date-parts") or [[None]])[0][0]
            if close(t, r["title"]) and (not r.get("year") or not y or abs(int(y) - int(r["year"])) <= 1):
                r["_try_doi"] = it["DOI"].lower()
                n_cr += 1
                break
        if i % 100 == 0:
            print(f"  crossref {i}/{len(todo)}", flush=True)
    print(f"DOI from arXiv bibcode: {n_arx}; from Crossref: {n_cr}")
    dois = sorted({r.get("doi") or r.get("_try_doi") for r in todo if r.get("doi") or r.get("_try_doi")})
    by_doi = {}
    for w in openalex.batch("doi", dois, cache):
        by_doi[(w.get("doi") or "").replace("https://doi.org/", "").lower()] = w
    hit = 0
    for r in todo:
        w = by_doi.get(r.get("doi") or r.get("_try_doi") or "")
        if w and close(w.get("display_name") or "", r["title"]):
            hit += 1
            r["openalex"], r["cited_by"] = openalex.short(w["id"]), w.get("cited_by_count")
            r["references_oa"] = [openalex.short(x) for x in w.get("referenced_works") or []]
            if not r.get("doi") and not r["_try_doi"].startswith("10.48550"):
                r["doi"] = r["_try_doi"]
    print(f"matched via DOI: {hit}")
    # 3: OpenAlex title search for the rest, within budget
    left = [r for r in todo if not r.get("openalex")]
    n_s = 0
    for r in left[: int(max_searches)]:
        t = re.sub(r"[^\w\s-]", " ", r["title"])[:200]
        q = urllib.parse.urlencode({"filter": "title.search:" + t, "per-page": 5,
                                    "select": "id,display_name,publication_year,cited_by_count,referenced_works,doi"})
        res = openalex.get(f"{openalex.API}?{q}", cache).get("results", [])
        for w in res:
            y = w.get("publication_year")
            if close(w.get("display_name") or "", r["title"]) and (not r.get("year") or not y or abs(y - r["year"]) <= 1):
                r["openalex"], r["cited_by"] = openalex.short(w["id"]), w.get("cited_by_count")
                r["references_oa"] = [openalex.short(x) for x in w.get("referenced_works") or []]
                n_s += 1
                break
    print(f"matched via title search: {n_s} of {min(len(left), int(max_searches))} searched; "
          f"{len(left) - n_s} still unmatched")
    for r in recs:
        r.pop("_try_doi", None)
    with open(merged, "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
