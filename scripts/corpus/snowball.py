"""Citation snowballing from the current map, in both directions.

Backward: works referenced by >= MIN papers of the map (not background science) that the map lacks.
Forward:  works that cite >= MIN papers of the map, found with OpenAlex `cites:` filters.
Works already judged by an earlier round (anything in MERGED, kept or dropped) are skipped.
Candidates are written with abstracts (fetched in batches) for classification; abstracts are
not stored in the published corpus.

Usage: python scripts/corpus/snowball.py PAPERS.jsonl WORK_DIR CACHE_DIR OUT.jsonl [MIN]
"""
from __future__ import annotations

import collections
import glob
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import openalex  # noqa: E402

LIGHT = "id,display_name,publication_year,referenced_works,doi,type"


def forward(core: list[str], cache: Path) -> dict[str, dict]:
    """All works citing any core work; returns id -> light record (with referenced_works)."""
    out = {}
    for i in range(0, len(core), 50):
        part = core[i:i + 50]
        cursor = "*"
        while cursor:
            q = urllib.parse.urlencode({"filter": "cites:" + "|".join(part), "per-page": 200,
                                        "cursor": cursor, "select": LIGHT})
            data = openalex.get(f"{openalex.API}?{q}", cache)
            for w in data.get("results", []):
                out[openalex.short(w["id"])] = w
            cursor = (data.get("meta") or {}).get("next_cursor")
            if not data.get("results"):
                break
        if i % 500 == 0:
            print(f"  forward {i}/{len(core)}: {len(out)} citing works", flush=True)
    return out


def main(papers: str, work: str, cache_dir: str, out: str, min_links: str = "2") -> None:
    cache, work, k = Path(cache_dir), Path(work), int(min_links)
    P = [json.loads(l) for l in open(papers, encoding="utf-8")]
    core = sorted({p["openalex"] for p in P if p.get("openalex") and not p.get("context")})
    inside = {p["openalex"] for p in P if p.get("openalex")}
    judged = set(inside)
    refs = collections.defaultdict(list)
    files = [work / "merged.jsonl"] + [Path(f) for f in glob.glob(str(work / "recovered_*.jsonl"))]
    for f in files:
        for l in open(f, encoding="utf-8"):
            r = json.loads(l)
            if r.get("openalex"):
                judged.add(r["openalex"])
                refs[r["openalex"]] = r.get("references_oa") or refs[r["openalex"]]
    for f in glob.glob(str(work / "snow_*.jsonl")):  # earlier snowball rounds already classified
        for l in open(f, encoding="utf-8"):
            judged.add(json.loads(l)["openalex"])
    core_set = set(core)
    back = collections.Counter()
    for c in core:
        for x in set(refs.get(c) or []):
            if x not in judged:
                back[x] += 1
    back_pick = {x: n for x, n in back.items() if n >= k}
    print(f"core {len(core)}; backward: {len(back)} outside works cited, {len(back_pick)} cited by >= {k}")
    fw = forward(core, cache)
    fwd_pick = {}
    for wid, w in fw.items():
        if wid in judged:
            continue
        n = len({openalex.short(x) for x in w.get("referenced_works") or []} & core_set)
        if n >= k:
            fwd_pick[wid] = n
    print(f"forward: {len(fw)} citing works, {len(fwd_pick)} new ones citing >= {k} map papers")
    pick = sorted(set(back_pick) | set(fwd_pick))
    works = openalex.batch("openalex_id", pick, cache)
    with open(out, "w", encoding="utf-8") as fh:
        for w in works:
            r = openalex.work_record(w)
            r["references_oa"] = [openalex.short(x) for x in w.get("referenced_works") or []]
            r["cited_by_map"] = back_pick.get(r["openalex"], 0)
            r["cites_map"] = fwd_pick.get(r["openalex"], 0)
            r["source"] = "openalex-snowball"
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"wrote {len(works)} candidates to {out}")


if __name__ == "__main__":
    main(*sys.argv[1:])
