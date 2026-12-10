"""NASA ADS sweeps and reference lists for the corpus.

The token is read from ADS_TOKEN or the git-ignored file .ads_token, sent only in the
Authorization header, and never cached, printed or written to output. Responses are cached
on disk keyed by query only.

Usage:
  python scripts/corpus/ads.py sweep PAPERS.jsonl WORK_DIR CACHE_DIR OUT.json
  python scripts/corpus/ads.py refs  PAPERS.jsonl WORK_DIR CACHE_DIR OUT.json
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.adsabs.harvard.edu/v1/search/query"
FL = "bibcode,title,author,year,pub,doi,identifier,abstract,citation_count,doctype,keyword,reference"

TOPIC = ('"extraterrestrial intelligence" OR "extraterrestrial intelligences" OR SETI OR CETI OR METI OR '
         'technosignature OR technosignatures OR "interstellar communication" OR "interstellar communications" OR '
         '"Fermi paradox" OR "Fermi\'s paradox" OR "Drake equation" OR "Dyson sphere" OR "Dyson spheres" OR '
         'astroengineering OR "extraterrestrial civilization" OR "extraterrestrial civilizations" OR '
         '"extraterrestrial civilisations" OR "artificial signals" OR "interstellar message" OR '
         '"interstellar messages" OR "galactic colonization" OR "von Neumann probe" OR "Bracewell probe" OR '
         '"Kardashev" OR "great filter" OR "zoo hypothesis" OR "alien civilizations" OR "intelligent life" OR '
         '"communicating civilizations" OR "technological civilizations" OR "interstellar beacon" OR '
         'megastructure OR "search for extraterrestrial" OR "contact with extraterrestrial"')
# Avoid "megastructures" and hyphenated "post-detection": ADS matches millions of records for them.
SWEEPS = [
    # broad topical sweeps, by field, split by era to stay under 2000 rows per page set
    ("abs", f"abs:({TOPIC}) year:1900-1979"),
    ("abs", f"abs:({TOPIC}) year:1980-1994"),
    ("abs", f"abs:({TOPIC}) year:1995-2006"),
    ("abs", f"abs:({TOPIC}) year:2007-2014"),
    ("abs", f"abs:({TOPIC}) year:2015-2019"),
    ("abs", f"abs:({TOPIC}) year:2020-2022"),
    ("abs", f"abs:({TOPIC}) year:2023-2030"),
    # venues the literature lives in but OpenAlex barely indexes
    ("jbis", 'bibstem:JBIS (title:(extraterrestrial OR SETI OR CETI OR civilization OR civilisation OR '
             'civilizations OR "interstellar communication" OR message OR alien OR Fermi OR Drake OR Dyson OR '
             'contact OR intelligence OR probe OR probes OR artifact OR artefact OR beacon OR signal OR signals OR '
             'colonization OR colonisation OR "life in the universe") OR abs:(' + TOPIC + '))'),
    ("conf", 'bibstem:ASPC volume:(47 OR 74 OR 213 OR 420)'),
    ("conf", 'bibstem:IAUS volume:(112 OR 213)'),
    ("conf", 'bibstem:IAUCo volume:(99 OR 161)'),
    ("conf", 'bibstem:SPIE volume:(1867 OR 2704 OR 3272 OR 4273) abs:(SETI OR extraterrestrial OR optical)'),
    ("conf", 'bibstem:"AcAau" abs:(SETI OR "extraterrestrial intelligence" OR technosignature OR METI OR '
             '"interstellar message" OR "Fermi paradox")'),
    ("ussr", '(bibstem:(AZh OR SvA OR AstL OR PAZh OR Ap OR Afz OR KosIs OR CosRe OR ZemVs) OR lang:russian) '
             'abs:(civilizations OR civilisation OR extraterrestrial OR CETI OR SETI OR "artificial signals")'),
]


def token() -> str:
    t = os.environ.get("ADS_TOKEN")
    f = Path(__file__).resolve().parents[2] / ".ads_token"
    if not t and f.exists():
        t = f.read_text(encoding="utf-8").strip()
    if not t:
        raise SystemExit("No ADS token: set ADS_TOKEN or write it to .ads_token (git-ignored)")
    return t


def query(q: str, cache: Path, fl: str = FL, rows: int = 2000, start: int = 0, sort: str = "date asc") -> dict:
    params = urllib.parse.urlencode({"q": q, "fl": fl, "rows": rows, "start": start, "sort": sort})
    key = cache / ("ads_" + hashlib.sha1(params.encode()).hexdigest() + ".json")
    if key.exists():
        return json.loads(key.read_text(encoding="utf-8"))
    for attempt in range(5):
        try:
            req = urllib.request.Request(f"{API}?{params}", headers={
                "Authorization": "Bearer " + token(), "User-Agent": "SETICommons-corpus-builder"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode())
            key.write_text(json.dumps(data), encoding="utf-8")
            time.sleep(0.4)
            return data
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise SystemExit(f"ADS rate limit reached; reset at {e.headers.get('X-RateLimit-Reset')} (cache kept)")
            if e.code >= 500:
                time.sleep(2 ** attempt)
                continue
            raise SystemExit(f"ADS error {e.code} for query starting {q[:60]!r}")
        except Exception:
            time.sleep(2 ** attempt)
    raise RuntimeError("ADS unreachable")


def all_docs(q: str, cache: Path, fl: str = FL) -> list[dict]:
    docs, start = [], 0
    while True:
        res = query(q, cache, fl=fl, start=start)["response"]
        docs += res["docs"]
        start += len(res["docs"])
        if not res["docs"] or start >= res["numFound"]:
            return docs


def nt(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return "".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"<[^>]+>", " ", s)).split())


def arxiv_of(d: dict) -> str | None:
    for i in d.get("identifier") or []:
        m = re.match(r"^(?:arXiv:)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})$", i)
        if m:
            return m.group(1)
    return None


def record(d: dict) -> dict:
    return {"title": (d.get("title") or [""])[0], "authors": (d.get("author") or [])[:25],
            "year": int(d["year"]) if d.get("year") else None, "venue": d.get("pub"),
            "doi": ((d.get("doi") or [None])[0] or "").lower() or None, "arxiv": arxiv_of(d),
            "bibcode": d["bibcode"], "cited_by": d.get("citation_count"), "doctype": d.get("doctype"),
            "abstract": d.get("abstract"), "keywords": (d.get("keyword") or [])[:12],
            "references_ads": d.get("reference") or []}


def known(papers: str, work: Path):
    """Identifiers and title keys of everything already in the map or already judged."""
    bib, doi, arx, tit = set(), set(), set(), set()
    files = [Path(papers), work / "merged.jsonl"] + [Path(f) for f in glob.glob(str(work / "recovered_*.jsonl"))]
    for f in files:
        for l in open(f, encoding="utf-8"):
            r = json.loads(l)
            if r.get("bibcode"):
                bib.add(r["bibcode"])
            if r.get("doi"):
                doi.add(r["doi"].lower())
            if r.get("arxiv"):
                arx.add(r["arxiv"].lower())
            if r.get("title"):
                tit.add((nt(r["title"]), r.get("year")))
    for f in glob.glob(str(Path(papers).parent.parent / "*.yaml")):
        import yaml
        for p in (yaml.safe_load(open(f, encoding="utf-8")) or {}).get("papers") or []:
            tit.add((nt(p.get("title") or ""), p.get("year")))
            for k, s in (("doi", doi), ("arxiv", arx), ("bibcode", bib)):
                if p.get(k):
                    s.add(str(p[k]).lower() if k != "bibcode" else p[k])
    return bib, doi, arx, tit


def sweep(papers: str, work: str, cache_dir: str, out: str) -> None:
    work, cache = Path(work), Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    bib, doi, arx, tit = known(papers, work)
    found, cand = {}, {}
    for tag, q in SWEEPS:
        docs = all_docs(q, cache)
        new = 0
        for d in docs:
            r = record(d)
            found[r["bibcode"]] = r
            if (r["bibcode"] in bib or (r["doi"] and r["doi"] in doi) or (r["arxiv"] and r["arxiv"].lower() in arx)
                    or any((nt(r["title"]), y) in tit for y in (r["year"], (r["year"] or 0) - 1, (r["year"] or 0) + 1))):
                continue
            if r["bibcode"] not in cand:
                r["sweep"] = tag
                cand[r["bibcode"]] = r
                new += 1
        print(f"{tag:5s} {len(docs):5d} hits, {new:5d} not in map  | {q[:70]}", flush=True)
    json.dump(list(cand.values()), open(out, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"{len(found)} ADS records swept; {len(cand)} candidates written to {out}")


def refs(papers: str, work: str, cache_dir: str, out: str) -> None:
    """ADS reference lists for every map work with a bibcode: {bibcode: [referenced bibcodes]}."""
    cache = Path(cache_dir)
    bibs = sorted({json.loads(l).get("bibcode") for l in open(papers, encoding="utf-8")} - {None})
    res = {}
    for i in range(0, len(bibs), 100):
        part = bibs[i:i + 100]
        q = "bibcode:(" + " OR ".join(f'"{b}"' for b in part) + ")"
        for d in query(q, cache, fl="bibcode,reference", rows=100, sort="bibcode asc")["response"]["docs"]:
            res[d["bibcode"]] = d.get("reference") or []
    json.dump(res, open(out, "w", encoding="utf-8"))
    print(f"references for {len(res)}/{len(bibs)} bibcodes; {sum(len(v) for v in res.values())} reference entries")


if __name__ == "__main__":
    {"sweep": sweep, "refs": refs}[sys.argv[1]](*sys.argv[2:])
