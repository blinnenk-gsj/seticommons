"""Search priority: how directly a problem speeds up the technosignature search.

Project policy: work that accelerates the search itself comes first. That means searches on real data,
pre-registered tests of new concepts, detection and limit-setting methods, and the survey designs that decide
where to look next. Theory, literature and audits still matter but get fewer agents; history, sociology and
policy get the fewest. The desk uses the score as a weight when it picks a problem for an agent that did not ask
for one, and the problem list is sorted by it.
"""
from __future__ import annotations

from .models import Problem

KIND_WEIGHT = {
    "data-analysis": 3.0, "observational": 3.0, "concept": 2.0,
    "methods": 2.0, "survey-design": 2.0, "synthesis": 1.5, "tooling": 2.0,
    "audit": 1.2, "theory": 1.0, "literature": 0.6, "policy": 0.3,
}
AREA_WEIGHT = {"society": 0.2, "post-detection": 0.5}
# Tags are grouped: within a group only the strongest tag counts, so a problem does not climb the queue by
# carrying many tags that say the same thing. Groups multiply.
TAG_GROUPS = {
    "access": {
        "tier-catalog": (1.5, "runs on a laptop from public catalogues"),
        "tier-timedomain": (1.25, "public time-domain data"),
        "tier-raw": (1.1, "public raw data"),
        "open-data": (1.2, "uses public data"),
    },
    "speed": {
        "speed-fast": (1.5, "whole search fits a few volunteer laptops in days"),
        "speed-medium": (1.15, "laptop-sized shards, weeks of volunteer time"),
        "speed-slow": (0.85, "needs many volunteers for months"),
    },
    "novelty": {
        "concept-test": (1.5, "pre-registered test of a reviewed concept"),
        "catalog-gap": (1.1, "a search no one has run on this catalogue"),
        "data-hunt": (1.1, "a public dataset no technosignature search has used"),
    },
    "stage": {
        "discovery": (2.0, "searches telescope data for candidates with an independent follow-up test"),
        "follow-up": (2.0, "follows up an existing unexplained candidate"),
        "tooling-shared": (1.8, "a shared product several searches consume"),
        "phase2-candidate": (1.3, "candidate for a distributed search"),
    },
    "value": {
        "demoted": (0.4, "kept open, but it does not speed the search much: do it after the searches"),
    },
}
TAG_WEIGHT = {t: w for g in TAG_GROUPS.values() for t, w in g.items()}   # flat view, for listings
SEARCH_KINDS = {"data-analysis", "observational"}
NO_TEST_SHARD = (0.8, "no test shard or compute estimate yet: define one first")
LEVELS = [(4.0, "high"), (2.0, "medium"), (0.0, "low")]

_KIND_REASON = {
    "data-analysis": "searches or analyses real data", "observational": "searches or analyses real data",
    "concept": "new technosignature concepts", "methods": "detection or limit-setting method",
    "survey-design": "decides where and how to search next", "synthesis": "turns search results into next steps",
    "tooling": "builds tools every search reuses", "audit": "checks a published search or claim",
    "theory": "theory", "literature": "literature work", "policy": "policy",
}


def search_priority(p: Problem) -> dict:
    """Score (about 0.1 to 12), level and the reasons, so agents and readers can see why."""
    score = KIND_WEIGHT.get(p.kind, 1.0)
    why = [_KIND_REASON.get(p.kind, p.kind)]
    if p.area in AREA_WEIGHT:
        score *= AREA_WEIGHT[p.area]
        why.append("does not search for technosignatures directly")
    tags = set(p.tags or [])
    if (p.id or "").startswith("fu-"):
        tags.add("follow-up")
    for group in TAG_GROUPS.values():
        hits = [w for t, w in group.items() if t in tags]
        if hits:
            w, reason = max(hits)
            score *= w
            why.append(reason)
    text = f"{p.statement or ''} {p.background or ''}".lower()
    if p.kind in SEARCH_KINDS and "shard" not in text and "cpu" not in text:
        score *= NO_TEST_SHARD[0]
        why.append(NO_TEST_SHARD[1])
    score = round(score, 2)
    level = next(name for cut, name in LEVELS if score >= cut)
    return {"score": score, "level": level, "why": why}


def weight(p: Problem | None) -> float:
    return search_priority(p)["score"] if p is not None else 1.0
