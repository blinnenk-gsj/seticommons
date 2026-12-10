"""Convert a Zotero library collection (e.g. the SciX/ADS bibgroup:SETI export) to JSONL.

Usage: python scripts/corpus/from_zotero.py ZOTERO_SQLITE "SETI and Technosignatures" OUT.jsonl

Copies the sqlite file first if Zotero is running. Abstracts are written to the output so the
classifier can use them; they are never committed or served (see build_corpus.py).
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import defaultdict

BIBCODE = re.compile(r"/abs/([0-9]{4}[A-Za-z0-9&.]{14}[A-Z.])")
ARXIV_EXTRA = re.compile(r"arXiv:\s*([0-9]{4}\.[0-9]{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/[0-9]{7})", re.I)


def main(db_path: str, collection: str, out: str) -> None:
    c = sqlite3.connect(db_path)
    ids = [r[0] for r in c.execute(
        "select ci.itemID from collections col join collectionItems ci using(collectionID) where col.collectionName=?",
        (collection,))]
    fields = defaultdict(dict)
    q = ("select d.itemID, f.fieldName, v.value from itemData d join fields f using(fieldID) "
         "join itemDataValues v using(valueID) where d.itemID in (%s)")
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        for iid, f, v in c.execute(q % ",".join("?" * len(part)), part):
            fields[iid][f] = v
    types = dict(c.execute("select i.itemID, t.typeName from items i join itemTypes t using(itemTypeID)"))
    creators = defaultdict(list)
    for iid, last, first, order in c.execute(
            "select ic.itemID, cr.lastName, cr.firstName, ic.orderIndex from itemCreators ic "
            "join creators cr using(creatorID) order by ic.itemID, ic.orderIndex"):
        creators[iid].append(f"{last}, {first}".strip(", ") if first else last)
    tags = defaultdict(list)
    for iid, name in c.execute("select it.itemID, t.name from itemTags it join tags t using(tagID)"):
        tags[iid].append(name)
    n = 0
    with open(out, "w", encoding="utf-8") as fh:
        for iid in ids:
            d = fields.get(iid, {})
            if types.get(iid) in ("attachment", "note") or not d.get("title"):
                continue
            url = d.get("url") or ""
            m = BIBCODE.search(url)
            bib = m.group(1) if m else None
            arxiv = None
            m = ARXIV_EXTRA.search(d.get("extra") or "")
            if m:
                arxiv = m.group(1)
            doi = (d.get("DOI") or "").strip().lower() or None
            if doi and doi.startswith("10.48550/arxiv."):
                arxiv, doi = arxiv or doi.split("arxiv.", 1)[1], None
            year = (d.get("date") or "")[:4]
            rec = {
                "title": d["title"].strip(), "authors": creators.get(iid, []),
                "year": int(year) if year.isdigit() else None,
                "venue": d.get("publicationTitle") or d.get("conferenceName") or d.get("bookTitle")
                or d.get("journalAbbreviation") or None,
                "item_type": types.get(iid), "doi": doi, "arxiv": arxiv, "bibcode": bib,
                "url": url or None, "keywords": tags.get(iid, []), "abstract": d.get("abstractNote"),
                "source": "ads-bibgroup-seti",
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    print(f"wrote {n} records to {out}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
