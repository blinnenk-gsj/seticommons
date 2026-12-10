"""Enrich a corpus JSONL with OpenAlex: ids, citation counts, references; find missing works.

Usage:
  python scripts/corpus/openalex.py enrich CORPUS.jsonl CACHE_DIR
  python scripts/corpus/openalex.py candidates CORPUS.jsonl CACHE_DIR MIN_CITING OUT.jsonl

Requests are batched (50 ids per call) and cached on disk, so the anonymous daily
allowance is enough. No contact details are sent.
"""
from __future__ import annotations

import collections
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.openalex.org/works"
SELECT = ("id,doi,title,display_name,publication_year,cited_by_count,referenced_works,ids,type,"
          "authorships,primary_location,abstract_inverted_index,language")


def api_key() -> str | None:
    """OpenAlex API key from OPENALEX_API_KEY or the git-ignored file .openalex_key (never cached or logged)."""
    import os
    k = os.environ.get("OPENALEX_API_KEY")
    f = Path(__file__).resolve().parents[2] / ".openalex_key"
    if not k and f.exists():
        k = f.read_text(encoding="utf-8").strip()
    return k or None


def get(url: str, cache: Path) -> dict:
    import hashlib
    key = cache / (hashlib.sha1(url.encode()).hexdigest() + ".json")  # cache key never includes the API key
    if key.exists():
        return json.loads(key.read_text(encoding="utf-8"))
    for attempt in range(5):
        try:
            k = api_key()
            full = url + (("&" if "?" in url else "?") + "api_key=" + urllib.parse.quote(k) if k else "")
            req = urllib.request.Request(full, headers={"User-Agent": "SETICommons-corpus-builder"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode())
            key.write_text(json.dumps(data), encoding="utf-8")
            time.sleep(0.15)
            return data
        except urllib.error.HTTPError as e:
            if e.code == 429 and float(e.headers.get("Retry-After") or 999) <= 30:
                time.sleep(float(e.headers.get("Retry-After") or 1) + 1)
                continue
            if e.code == 429:
                raise SystemExit(f"OpenAlex rate limit reached: {e.headers.get('Retry-After')} s; rerun later (cache kept)")
            if e.code >= 500:
                time.sleep(2 ** attempt)
                continue
            raise
        except Exception:
            time.sleep(2 ** attempt)
    raise RuntimeError(url)


def batch(filter_key: str, values: list[str], cache: Path) -> list[dict]:
    out = []
    for i in range(0, len(values), 50):
        part = values[i:i + 50]
        q = urllib.parse.urlencode({"filter": f"{filter_key}:" + "|".join(part), "per-page": 50, "select": SELECT})
        out += get(f"{API}?{q}", cache).get("results", [])
    return out


def short(oa_id: str) -> str:
    return oa_id.rsplit("/", 1)[-1]


def abstract(inv: dict | None) -> str | None:
    if not inv:
        return None
    pos = sorted((p, w) for w, ps in inv.items() for p in ps)
    return " ".join(w for _, w in pos)


def work_record(w: dict) -> dict:
    loc = (w.get("primary_location") or {}).get("source") or {}
    ids = w.get("ids") or {}
    doi = (w.get("doi") or "").replace("https://doi.org/", "").lower() or None
    arxiv = None
    if doi and doi.startswith("10.48550/arxiv."):
        arxiv, doi = doi.split("arxiv.", 1)[1], None
    return {"title": (w.get("display_name") or w.get("title") or "").strip(),
            "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:30] if a.get("author")],
            "year": w.get("publication_year"), "venue": loc.get("display_name"), "item_type": w.get("type"),
            "doi": doi, "arxiv": arxiv, "bibcode": None, "url": ids.get("openalex"),
            "openalex": short(w["id"]), "cited_by": w.get("cited_by_count"), "language": w.get("language"),
            "abstract": abstract(w.get("abstract_inverted_index")), "keywords": []}


def load(path):
    return [json.loads(l) for l in open(path, encoding="utf-8")]


def enrich(corpus: str, cache_dir: str) -> None:
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    recs = load(corpus)
    dois = sorted({r["doi"] for r in recs if r.get("doi")})
    arx = sorted({"10.48550/arxiv." + r["arxiv"].lower() for r in recs if r.get("arxiv") and not r.get("doi")})
    works = batch("doi", dois, cache) + batch("doi", arx, cache)
    by_doi = {}
    for w in works:
        d = (w.get("doi") or "").replace("https://doi.org/", "").lower()
        by_doi[d] = w
    hit = 0
    for r in recs:
        key = r.get("doi") or ("10.48550/arxiv." + r["arxiv"].lower() if r.get("arxiv") else None)
        w = by_doi.get(key) if key else None
        if w:
            hit += 1
            r["openalex"] = short(w["id"])
            r["cited_by"] = w.get("cited_by_count")
            r["references_oa"] = [short(x) for x in w.get("referenced_works") or []]
    with open(corpus, "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"matched {hit}/{len(recs)} records in OpenAlex")


def candidates(corpus: str, cache_dir: str, min_citing: str, out: str) -> None:
    cache = Path(cache_dir)
    recs = load(corpus)
    inside = {r["openalex"] for r in recs if r.get("openalex")}
    cnt = collections.Counter()
    for r in recs:
        for x in set(r.get("references_oa") or []):
            if x not in inside:
                cnt[x] += 1
    pick = [k for k, v in cnt.items() if v >= int(min_citing)]
    print(f"{len(cnt)} outside works cited; {len(pick)} cited by >= {min_citing} corpus papers")
    works = batch("openalex_id", pick, cache)
    with open(out, "w", encoding="utf-8") as fh:
        for w in works:
            rec = work_record(w)
            rec["cited_by_corpus"] = cnt[rec["openalex"]]
            rec["references_oa"] = [short(x) for x in w.get("referenced_works") or []]
            rec["source"] = "openalex-citation-closure"
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"wrote {len(works)} candidates to {out}")


if __name__ == "__main__" and sys.argv[1] != "search":
    {"enrich": enrich, "candidates": candidates}[sys.argv[1]](*sys.argv[2:])


SEARCHES = [
    "extraterrestrial intelligence", "extraterrestrial civilizations", "extraterrestrial civilization",
    "interstellar communication", "search for extraterrestrial", "SETI", "CETI", "Fermi paradox",
    "interstellar probe", "interstellar travel", "galactic colonization", "technological civilizations",
    "Drake equation", "Dyson sphere", "astroengineering", "message to extraterrestrial",
    "contact with extraterrestrial", "von Neumann probe", "zoo hypothesis", "Kardashev",
    "life in the universe intelligent", "artificial signals", "interstellar beacon", "alien artifacts",
    "technosignature", "biosignature technological", "radio search civilizations", "optical SETI laser pulses",
    "lunar artifacts extraterrestrial", "interstellar language", "anticryptography", "post-detection",
]


def search(cache_dir: str, years: str, out: str, corpus: str) -> None:
    """Title/abstract searches in a year range; drops works already in the corpus."""
    cache = Path(cache_dir)
    recs = load(corpus)
    inside = {r.get("openalex") for r in recs} | {r.get("doi") for r in recs if r.get("doi")}
    seen, n = {}, 0
    for term in SEARCHES:
        for page in (1, 2):
            q = urllib.parse.urlencode({"search": term, "filter": f"publication_year:{years}",
                                        "per-page": 200, "page": page, "select": SELECT})
            res = get(f"{API}?{q}", cache).get("results", [])
            for w in res:
                r = work_record(w)
                if r["openalex"] in inside or (r["doi"] and r["doi"] in inside) or r["openalex"] in seen:
                    continue
                r["source"], r["query"] = "openalex-search", term
                r["references_oa"] = [short(x) for x in w.get("referenced_works") or []]
                seen[r["openalex"]] = r
            if len(res) < 200:
                break
    with open(out, "w", encoding="utf-8") as fh:
        for r in seen.values():
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote {len(seen)} search hits ({years}) to {out}")


if __name__ == "__main__" and sys.argv[1] == "search":
    search(*sys.argv[2:])
