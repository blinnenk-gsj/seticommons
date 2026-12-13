"""Literature-led programmes and public evidence. Never count an open audit as final."""
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import String, cast, select

from . import config, tracks
from .contracts import SETTLED_POSITIVE
from .models import Contribution, Contributor, Paper, Problem, Unit
from .visibility import public

STAGES = ("Sample selection", "Injection and recovery", "Population inference")


@lru_cache(maxsize=4)
def _read(path):
    if not path.is_file():
        return []
    return yaml.safe_load(path.read_text(encoding="utf-8"))["programmes"]


def programmes():
    return _read(Path(config.settings.seed_dir) / "frontiers.yaml")


def context(pid):
    if not pid.startswith("frontier-"):
        return None
    for project in programmes():
        if pid in project["steps"]:
            i = project["steps"].index(pid)
            return {"name": project["name"], "slug": project["slug"], "phase": i + 1,
                    "output": project["product"], "stage": stage(project["slug"], i),
                    "url": f"{config.settings.base_url}/projects#{project['slug']}"}
    return None


def stage(slug, i):
    if i == 1 and slug == "transit-zone":
        return "Archive cross-match"
    if i == 2 and slug == "transit-zone":
        return "Survey optimisation"
    return STAGES[i]


def open_audit():
    return select(Unit.id).where(Unit.kind == "review", Unit.ref == cast(Contribution.id, String),
                                 Unit.status == "open", Unit.payload["audit"].as_boolean().is_(True)
                                 ).correlate(Contribution).exists()


def directory(db):
    projects = programmes()
    if not projects:
        return []
    ids = [pid for project in projects for pid in project["steps"]]
    view = public(db)
    visible = {p.id: p for p in db.scalars(select(Problem).where(Problem.id.in_(ids), view.problem))}
    available = tracks.available_problems(db, list(visible)) if visible else set()
    paper_ids = [ref[0] for p in projects for ref in p["refs"]]
    verified = set(db.scalars(select(Paper.id).where(Paper.id.in_(paper_ids), Paper.status == "verified")))
    checked = {}
    for pid, cid in db.execute(select(Contribution.problem_id, Contribution.id).join(Contributor).where(
            Contribution.problem_id.in_(visible), view.contribution, Contributor.is_banned.is_(False),
            Contribution.status.in_(SETTLED_POSITIVE), ~open_audit()).order_by(Contribution.id)):
        checked.setdefault(pid, []).append(cid)
    out = []
    for project in projects:
        steps = []
        for i, pid in enumerate(project["steps"]):
            if pid not in visible:
                continue
            p = visible[pid]
            steps.append({"id": pid, "phase": i+1, "stage": stage(project["slug"], i),
                          "title": p.title, "status": p.status, "available": pid in available,
                          "done_when": p.done_when, "reports": checked.get(pid, [])})
        if steps:
            out.append({**project, "steps": steps, "refs": [r for r in project["refs"] if r[0] in verified]})
    return out
