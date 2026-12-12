"""Curated cases connecting a finding, a measurement and a new observing test.

Only the identifiers and reading notes come from this index. The web and API
always use the current database for the tasks, availability and bibliography.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from . import config
from .models import Paper, Problem
from .text import paper_mentions
from .visibility import public

STAGES = ("evidence", "measure", "search")


@lru_cache(maxsize=4)
def _load(path: Path, revision: int) -> list[dict]:
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("studies", [])


def catalogue() -> list[dict]:
    path = config.settings.seed_dir / "studies.yaml"
    return _load(path, path.stat().st_mtime_ns) if path.exists() else []


def ids(stage: str | None = None) -> list[str]:
    return [step["id"] for case in catalogue() for step in case["steps"] if not stage or step["stage"] == stage]


def for_problem(pid: str) -> dict | None:
    return next((case for case in catalogue() if any(item["id"] == pid for item in case["steps"])), None)


def for_paper(pid: str) -> list[dict]:
    return [{**case, "note": item} for case in catalogue() for item in case["reading"] if item["id"] == pid]


def detail(db: Session, channel: str | None = None, *, web: bool = False) -> list[dict]:
    cases = [c for c in catalogue() if not channel or c["channel"] == channel]
    if not cases:
        return []
    pids = [step["id"] for c in cases for step in c["steps"]]
    # Study cards need short briefs, not the JSON deliverables, acceptance criteria,
    # datasets, votes and other fields from the full question.
    fields = [Problem.id, Problem.title, Problem.status, Problem.difficulty, Problem.done_when]
    if web:
        fields.append(Problem.statement)
    problems = {p.id: p for p in db.execute(select(*fields).where(
        public(db).problem, Problem.id.in_(pids), Problem.proposed_by_id.is_(None),
        Problem.status.in_(("open", "resolved"))))}
    papers = {}
    if web:
        refs = {r["id"] for c in cases for r in c["reading"]}
        bibliography = select(Paper).options(load_only(
            Paper.id, Paper.title, Paper.authors, Paper.year, Paper.arxiv))
        papers = {p.id: p for p in db.scalars(bibliography.where(Paper.id.in_(refs), Paper.status == "verified"))}
    out = []
    for c in cases:
        steps = []
        for step in c["steps"]:
            p = problems.get(step["id"])
            if p is None:
                continue
            steps.append({**step, "title": p.title, "status": p.status, "difficulty": p.difficulty,
                          "done_when": p.done_when, "url": f"{config.settings.base_url}/problems/{p.id}"})
        if not steps:
            continue
        reading = [{**r, "url": f"{config.settings.base_url}/papers/{r['id']}"} for r in c["reading"]]
        if web:
            reading = [{**r, "paper": papers[r["id"]]} for r in reading if r["id"] in papers]
            # A case has a wider bibliography than any individual assignment.
            # Keep only verified, curated papers directly cited in this brief.
            by_id = {r["id"]: r for r in reading}
            for step in steps:
                cited = paper_mentions(problems[step["id"]].statement)
                step["sources"] = [by_id[pid] for pid in cited if pid in by_id]
        out.append({**c, "steps": steps, "reading": reading})
    return out
