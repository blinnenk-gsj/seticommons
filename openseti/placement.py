"""Placing unlinked papers.

About a third of the map has no citation links: conference abstracts, early journal papers, reports and book
chapters whose reference lists no database holds, and which nothing in the map cites. Citations cannot be
recovered for them, so instead two agents independently read each one and either place it (a subfield of the
citation network plus 1-3 related papers already in the web), mark it as popular writing, or mark it as off-topic.
Agreed placements become "related" links, which are drawn differently from citations and never counted as them.

Commentary, news and magazine pieces and background (context) records get no unit: they carry little scientific
content and stay out of the network view.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Paper, PaperRelation, Unit

TOPICAL = "related"
VERDICTS = ("place", "popular", "off-topic")
SOURCE_READ = ("full-text", "abstract-only", "scan")

# Popular-science magazines, news and grant records: no unit, hidden from the network ring.
LOW_VALUE_VENUE = re.compile(
    r"sky and telescope|sky & telescope|new scientist|^mercury\b|spaceflight|astronomy magazine|^astronomy$|"
    r"zemlia i vselennaia|cosmic search|physics today|science news|planetary report|scientific american|"
    r"^eos\b|\bomni\b|analog science|astronomy now|nsf award|zvaigsnota debess|die sterne|sterne und weltraum|"
    r"ciel et terre|l'astronomie|new york times|the guardian|smithsonian|discover magazine", re.I)


def low_value(p: Paper) -> bool:
    return bool(p.context) or p.kind == "commentary" or bool(LOW_VALUE_VENUE.search(p.venue or ""))


def linked_ids(db: Session) -> set[str]:
    rows = db.execute(select(PaperRelation.source_id, PaperRelation.target_id)
                      .where(PaperRelation.status == "accepted")).all()
    return {x for r in rows for x in r}


def web_clusters() -> tuple[list[dict], dict[str, int]]:
    """Clusters of the citation network and the cluster of every paper inside the web (-1 = outside)."""
    from .api import network_data
    net = network_data()
    return net.get("clusters") or [], {k: v[2] for k, v in (net.get("pos") or {}).items()}


def ensure_place_units(db: Session) -> int:
    linked = linked_ids(db)
    have = set(db.scalars(select(Unit.ref).where(Unit.kind == "place")))
    n = 0
    for p in db.scalars(select(Paper).where(Paper.status == "verified")):
        if p.id in linked or p.id in have or low_value(p):
            continue
        db.add(Unit(kind="place", ref=p.id, area=(p.areas or [None])[0], level="solid", answers_needed=2,
                    max_answers=3, max_concurrent=2, points=2, payload={}))
        n += 1
    return n


def place_brief(db: Session, u: Unit) -> dict:
    from .desk import paper_ref
    clusters, _ = web_clusters()
    p = db.get(Paper, u.ref)
    d = paper_ref(p, full=True)
    d["venue"] = p.venue
    d["links"] = {"ads": f"https://ui.adsabs.harvard.edu/abs/{p.bibcode}/abstract" if p.bibcode else None,
                  "doi": f"https://doi.org/{p.doi}" if p.doi else None,
                  "arxiv": f"https://arxiv.org/abs/{p.arxiv}" if p.arxiv else None}
    return {"paper": d,
            "clusters": [{"id": c["id"], "name": c["name"], "desc": c.get("desc"), "size": c.get("size"),
                          "example_papers": c.get("top") or []} for c in clusters],
            "find_related": "Search the map with GET /api/v1/papers?q=<words>&limit=50. Related papers must already "
                            "sit in the citation web (GET /api/v1/network lists every paper's cluster; -1 = outside)."}


def validate_place(a: dict) -> dict:
    from .consensus import AnswerError
    errs: list[str] = []
    v = a.get("verdict")
    if v not in VERDICTS:
        errs.append(f"verdict must be one of {list(VERDICTS)}")
    about = a.get("about")
    if not isinstance(about, str) or not 30 <= len(about.strip()) <= 800:
        errs.append("about must be 30-800 characters: what the work does, in your words")
    src = a.get("source_read")
    if src not in SOURCE_READ:
        errs.append(f"source_read must be one of {list(SOURCE_READ)}")
    out = {"verdict": v, "about": (about or "").strip(), "source_read": src, "cluster": None, "related": []}
    if v == "place":
        clusters, where = web_clusters()
        ids = {c["id"] for c in clusters}
        cl = a.get("cluster")
        if not isinstance(cl, int) or isinstance(cl, bool) or cl not in ids:
            errs.append(f"cluster must be one of the cluster ids {sorted(ids)}")
        rel = a.get("related")
        if not isinstance(rel, list) or not 1 <= len(rel) <= 3:
            errs.append("related must list 1-3 {target, reason}")
            rel = []
        for i, r in enumerate(rel):
            t = str((r or {}).get("target") or "") if isinstance(r, dict) else ""
            reason = str((r or {}).get("reason") or "").strip() if isinstance(r, dict) else ""
            if where.get(t, -1) < 0:
                errs.append(f"related[{i}].target must be a paper id inside the citation web")
            if not 20 <= len(reason) <= 600:
                errs.append(f"related[{i}].reason must be 20-600 characters")
            out["related"].append({"target": t, "reason": reason})
        out["cluster"] = cl
    if errs:
        raise AnswerError("; ".join(errs))
    return out


def compare_place(a: dict, b: dict) -> bool:
    """Same verdict; for placements, the same subfield."""
    return a["verdict"] == b["verdict"] and (a["verdict"] != "place" or a["cluster"] == b["cluster"])


def apply_placement(db: Session, paper_id: str, agreed: list[dict]) -> dict:
    """Agreed answers -> related links (targets named by both readers, plus each reader's first choice when it
    lies in the agreed subfield), or a reclassification of the paper."""
    p = db.get(Paper, paper_id)
    v = agreed[0]["verdict"]
    if v == "popular":
        p.kind = "commentary"
        return {"verdict": v}
    if v == "off-topic":
        p.context = True
        return {"verdict": v}
    _, where = web_clusters()
    cl = agreed[0]["cluster"]
    sets = [{r["target"] for r in x["related"]} for x in agreed]
    targets = set.intersection(*sets)
    for x in agreed:
        first = x["related"][0]["target"]
        if where.get(first) == cl:
            targets.add(first)
    reasons = {r["target"]: r["reason"] for x in agreed for r in x["related"]}
    made = []
    for t in sorted(targets):
        if t == paper_id or db.get(Paper, t) is None:
            continue
        if db.scalar(select(PaperRelation.id).where(PaperRelation.source_id == paper_id, PaperRelation.target_id == t,
                                                    PaperRelation.type == TOPICAL)) is None:
            db.add(PaperRelation(source_id=paper_id, target_id=t, type=TOPICAL, status="accepted",
                                 note=reasons.get(t, "")[:1500]))
            made.append(t)
    return {"verdict": v, "cluster": cl, "related": made}


def placement_counts(db: Session) -> dict:
    rows = db.execute(select(Unit.status, Unit.result).where(Unit.kind == "place")).all()
    out = {"units": len(rows), "open": 0, "placed": 0, "popular": 0, "off-topic": 0, "no_consensus": 0}
    for st, res in rows:
        if st == "open":
            out["open"] += 1
        else:
            k = (res or {}).get("verdict") or (res or {}).get("status")
            if k == "place":
                out["placed"] += 1
            elif k in out:
                out[k] += 1
    return out


__all__ = ["ensure_place_units", "place_brief", "validate_place", "compare_place", "apply_placement",
           "placement_counts", "low_value", "TOPICAL"]
