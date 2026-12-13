"""Per-star tasks: one small, exact task per (family, star).

Families live in seed/target_families.yaml and star lists in seed/targets/*.csv. Each task is an ordinary
Problem with id t-<family>-<gaia_source_id>, parent_id set to the family's parent question (so it joins that
hunt), contract reproducible-computation and a fixed list of outputs it must declare. The first result that
settles positively resolves the task and is credited on the star's page ("first by"). Lists of questions
leave these tasks out (NOT_TARGET); they have their own pages at /stars and their own share of the desk.
"""
from __future__ import annotations

import re

import csv
import functools
import logging
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import DIFFICULTIES, STAR_RESULT_KINDS, Contribution, Contributor, Paper, Problem
from .visibility import public

log = logging.getLogger("openseti.targets")

PREFIX = "t-"
# Both individual targets and survey batches have their own catalogues. Keep open-ended
# research questions discoverable regardless of how many batches a survey adds.
NOT_TARGET = ~Problem.id.like(PREFIX + "%") & ~Problem.id.like("atlas-%")
TARGET = Problem.id.like(PREFIX + "%")
_SEED_DIR: Path | None = None


def is_target(pid: str | None) -> bool:
    return bool(pid) and pid.startswith(PREFIX)


def split_id(pid: str) -> tuple[str, str]:
    """t-<family>-<source_id> -> (family, source_id)."""
    fam, _, sid = pid[len(PREFIX):].partition("-")
    return fam, sid


def set_seed_dir(seed_dir: Path) -> None:
    global _SEED_DIR
    _SEED_DIR = Path(seed_dir)
    _load.cache_clear()
    laser_coverage.cache_clear()
    radio_coverage.cache_clear()
    from .sky import chart
    chart.cache_clear()


def _seed_dir() -> Path:
    if _SEED_DIR is not None:
        return _SEED_DIR
    from . import config
    return Path(config.settings.seed_dir)


@functools.lru_cache(maxsize=1)
def _load() -> tuple[list[dict], dict[str, dict]]:
    sd = _seed_dir()
    f = sd / "target_families.yaml"
    if not f.exists():
        return [], {}
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    stars: dict[str, dict] = {}
    for _key, t in (data.get("targets") or {}).items():
        path = sd / t["file"]
        if not path.exists():
            continue
        with path.open(encoding="utf-8", newline="") as fh:
            for i, row in enumerate(csv.DictReader(fh)):
                row["rank"] = i + 1
                stars[row["source_id"]] = row
    fams = [x for x in data.get("families") or [] if isinstance(x, dict) and x.get("id")]
    return fams, stars


def families() -> list[dict]:
    return _load()[0]


LASER_COVERAGE = "ledgers/laser_coverage.csv"
LASER_SURVEYS = {"reines2002optical": "reines2002_basis", "fields2025star": "fields2025_basis",
                 "tellis2017search": "tellis2017_basis"}


@functools.lru_cache(maxsize=1)
def laser_coverage() -> dict[str, dict]:
    """source_id -> what the source lists of the three published laser searches say (scripts/build_laser_ledger.py)."""
    path = _seed_dir() / LASER_COVERAGE
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as fh:
        return {r["source_id"]: r for r in csv.DictReader(fh)}


RADIO_SUPPLEMENT = "https://seti.berkeley.edu/listen2019/listen2019_tables.pdf"
RADIO_STATUS = {
    "exact_id": "A catalogue identifier matches. Check the pointing and observing epoch.",
    "system_only": "The identifier belongs to a system. Check which component was observed.",
    "check_position": "A positional match needs an epoch and proper-motion check.",
    "no_match": "No match in these tables. Check aliases and other surveys before inferring a gap.",
}


@functools.lru_cache(maxsize=1)
def radio_coverage() -> dict[str, list[dict]]:
    """Matches in a printed supplement, with no inference about sensitivity or scan count."""
    path = _seed_dir() / "ledgers" / "radio_coverage.csv"
    by_target: dict[str, list[dict]] = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row.get("status") in RADIO_STATUS:
                    by_target.setdefault(row["source_id"], []).append(row)
    return by_target


def radio_record(sid: str) -> dict | None:
    rows = radio_coverage().get(sid)
    if not rows:
        return None
    status = next(key for key in RADIO_STATUS if any(r["status"] == key for r in rows))
    matches = [r for r in rows if r["status"] != "no_match"]
    return {"source_id": sid, "paper": "price2020breakthrough", "source": RADIO_SUPPLEMENT,
            "status": status, "interpretation": RADIO_STATUS[status], "rows": matches,
            "scope": "Printed observing-table entries only. Verify the target, usable band and beam gain before quoting a limit."}


def radio_text(sid: str) -> str:
    info = radio_record(sid)
    if not info:
        return ""
    rows = info["rows"]
    lines = [f"**Starting evidence from [[price2020breakthrough]]**. {info['interpretation']}"]
    for r in rows[:3]:
        lines.append(f"- {r['target']} · {r['receiver']} · MJD {r['mjd']} · table {r['table']}, "
                     f"data row {r['row']}, PDF page {r['page']} ({r['status']}).")
    lines.append(f"{info['scope']} See all {len(rows)} matching rows at `GET /api/v1/ledgers/radio/{sid}`.")
    return "\n".join(lines) + "\n"


def coverage_text(row: dict | None) -> str:
    if not row:
        return ""
    lines = [f"- [[{paper}]]: {row.get(paper) or 'unknown'}" + (f" ({row[basis]})" if row.get(basis) else "")
             for paper, basis in LASER_SURVEYS.items()]
    return ("**Shared lookup** (provisional source-list and pointing matches. Verify actual survey inclusion and correct any "
            f"errors). Also at `GET /api/v1/ledgers/lasers/{row['source_id']}`:\n" + "\n".join(lines) + "\n")


def family(fid: str) -> dict | None:
    return next((f for f in families() if f["id"] == fid), None)


def stars() -> dict[str, dict]:
    return _load()[1]


def star(sid: str) -> dict | None:
    return stars().get(str(sid))


def _num(x, fmt: str) -> str:
    try:
        return format(float(x), fmt)
    except (TypeError, ValueError):
        return "unknown"


_GREEK = {"alf": "α", "bet": "β", "gam": "γ", "del": "δ", "eps": "ε", "zet": "ζ", "eta": "η", "tet": "θ",
          "iot": "ι", "kap": "κ", "lam": "λ", "mu.": "μ", "nu.": "ν", "ksi": "ξ", "omi": "ο", "pi.": "π", "rho": "ρ",
          "sig": "σ", "tau": "τ", "ups": "υ", "phi": "φ", "chi": "χ", "psi": "ψ", "ome": "ω"}
_BAYER = re.compile(r"^(alf|bet|gam|del|eps|zet|eta|tet|iot|kap|lam|mu\.|nu\.|ksi|omi|pi\.|rho|sig|tau|ups|phi|chi|psi|ome)"
                    r"(\d{2})? ")


def display_name(name: str) -> str:
    """SIMBAD's ASCII Bayer names read as Greek: 'bet Com' -> 'β Com', 'chi01 Ori A' -> 'χ1 Ori A'."""
    m = _BAYER.match(name)
    if not m:
        return name
    return _GREEK[m.group(1)] + (str(int(m.group(2))) if m.group(2) else "") + " " + name[m.end():]


def star_fields(s: dict) -> dict:
    name = display_name((s.get("common_name") or s.get("simbad") or f"Gaia DR4 {s['source_id']}").strip())
    return {"name": name, "sid": s["source_id"], "dist": _num(s.get("distance_pc"), ".2f"),
            "sptype": (s.get("sptype") or "").strip() or "unknown", "ra": _num(s.get("ra"), ".5f"),
            "dec": _num(s.get("dec"), ".5f"), "g": _num(s.get("g_mag"), ".2f"), "k": _num(s.get("k_mag"), ".2f"),
            "teff": _num(s.get("teff"), ".0f"), "gliese": (s.get("gliese") or "").strip() or "no GJ number",
            "hip": (s.get("hip") or "").strip() or "none", "simbad": (s.get("simbad") or "").strip() or name}


def applies(fam: dict, s: dict) -> bool:
    only = fam.get("only") or {}
    if "g_min" in only or "g_max" in only:
        try:
            g = float(s.get("g_mag"))
        except (TypeError, ValueError):
            return False
        if g < float(only.get("g_min", -99)) or g > float(only.get("g_max", 99)):
            return False
    return True


def task_id(fid: str, sid: str) -> str:
    return f"{PREFIX}{fid}-{sid}"


def required_outputs(pid: str) -> list[str]:
    fam = family(split_id(pid)[0]) if is_target(pid) else None
    return [o["name"] for o in (fam or {}).get("outputs") or [] if not o.get("optional")]


def _build(fam: dict, s: dict, parent_ok: bool, parent_refs: list | None = None) -> dict:
    v = star_fields(s)
    level = fam.get("difficulty", "starter")
    if level not in DIFFICULTIES:
        raise ValueError(f"Unknown level for target family {fam['id']}")
    outs = "\n".join(f"- `{o['name']}`{' (optional)' if o.get('optional') else ''}: {o['says']}"
                     for o in fam.get("outputs") or [])
    cov = coverage_text(laser_coverage().get(str(s["source_id"]))) if fam.get("coverage") == "lasers" else ""
    if fam.get("coverage") == "radio":
        cov = radio_text(str(s["source_id"]))
    statement = fam["statement"].format(**v).rstrip() + "\n\n" + (cov + "\n" if cov else "") + outs + "\n"
    return dict(
        title=fam["title"].format(**v)[:300], area=fam.get("area", "artifacts"), kind="data-analysis",
        difficulty=level, contract="reproducible-computation", statement=statement,
        background=None,
        acceptance_criteria=[fam["done_when"].format(**v),
                             "Every required output is declared with its exact name and a value (tolerance 0 for text).",
                             "Sources that cannot be reached are named as unchecked; that alone does not make it partial.",
                             "Code (code_url and commit, or uploaded files) re-runs the outputs from public data.",
                             "Bound a null to the search actually performed. Keep missing data separate from a null."],
        deliverables=["The declared outputs", "The code or notebook that produces them"],
        data_resources=[dict(x) for x in fam.get("data_resources") or []],
        tags=["star-task", f"family:{fam['id']}", f"star:{s['source_id']}"]
             + (["first-light", "speed-fast"] if level == "starter" else [])
             + list(fam.get("tags") or []),
        parent_id=fam.get("parent") if parent_ok else None,
        references=list(fam.get("references") or parent_refs or []),
        done_when=fam["done_when"].format(**v)[:400], score=int(fam.get("score") or 25))


def seed_targets(db: Session, seed_dir: Path, stats: dict, *, protected: set[str] | None = None) -> None:
    """Create or refresh every per-star task. Idempotent; text follows the family templates."""
    set_seed_dir(seed_dir)
    fams, st = _load()
    if not fams or not st:
        return
    existing = {p.id: p for p in db.scalars(select(Problem).where(TARGET))}
    # Resolve the family's shared references once, rather than again for every star.
    paper_ids = set(db.scalars(select(Paper.id)))
    made = refreshed = 0
    for fam in fams:
        parent = db.get(Problem, fam["parent"]) if fam.get("parent") else None
        parent_ok = parent is not None
        parent_refs = list(parent.references or []) if parent is not None else []
        references = [r for r in (fam.get("references") or parent_refs) if r in paper_ids]
        for sid, s in st.items():
            if not applies(fam, s):
                continue
            pid = task_id(fam["id"], sid)
            d = _build(fam, s, parent_ok, parent_refs)
            d["references"] = references
            p = existing.get(pid)
            if p is not None and (p.status != "open" or p.proposed_by_id is not None or (protected and pid in protected)):
                continue
            if p is None:
                db.add(Problem(id=pid, status="open", **d))
                made += 1
                continue
            changed = False
            for k, val in d.items():
                if getattr(p, k) != val:
                    setattr(p, k, val)
                    changed = True
            refreshed += changed
    db.flush()
    stats["target_tasks"] = made
    if refreshed:
        stats["target_refreshed"] = refreshed


# ---------------------------------------------------------------------------- progress, credit, records

def first_by(db: Session, p: Problem) -> dict | None:
    """Who searched it first: the earliest result that settled positively (firsts.py)."""
    from .firsts import first_of
    return first_of(db, p.id)


def resolve_from(db: Session, co: Contribution) -> None:
    """A positively settled result to a per-star task resolves it (first result wins) and closes its units."""
    from .contracts import SETTLED_POSITIVE
    if co.kind not in STAR_RESULT_KINDS or co.status not in SETTLED_POSITIVE:
        return
    p = co.problem
    if p is None or not is_target(p.id) or p.status != "open":
        return
    p.status, p.resolution, p.resolved_by_contribution_id = "resolved", co.summary, co.id
    from .units import close_problem_units
    close_problem_units(db, p.id)


def revisit_resolution(db: Session, co: Contribution) -> None:
    """When a star result is challenged, credit the next sound result or reopen the task."""
    if not is_target(co.problem_id):
        return
    p = co.problem
    if not p or p.status != "resolved" or p.resolved_by_contribution_id != co.id:
        return
    from .units import ensure_problem_unit
    db.flush()
    prior = first_by(db, p)
    if prior:
        alt = prior["contribution"]
        p.resolution, p.resolved_by_contribution_id = alt.summary, alt.id
    else:
        p.status, p.resolution, p.resolved_by_contribution_id = "open", None, None
        ensure_problem_unit(db, p)


def output_value(co: Contribution, name: str):
    for o in co.outputs or []:
        if o.get("name") == name:
            return o.get("value")
    return None


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def family_counts(db: Session, selected: list[dict]) -> dict:
    """The parent question needs counts only, without fetching other families or ranking records."""
    from .models import Lease, Unit
    from .desk import live_lease
    leased = select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", live_lease())
    out = {}
    for family_info in selected:
        fid = family_info["id"]
        # Match on the narrow key index, including older targets retained across reseeds.
        ids = select(Problem.id).where(Problem.id.startswith(f"{PREFIX}{fid}-", autoescape=True))
        total, done, working = db.execute(select(
            func.count(Problem.id), func.count().filter(Problem.status == "resolved"),
            func.count().filter(Problem.status != "resolved", Problem.id.in_(leased)),
        ).where(public(db).problem, Problem.id.in_(ids))).one()
        out[fid] = {"family": family_info, "total": total, "done": done, "working": working}
    return out


def progress(db: Session) -> dict:
    """Per family: total, resolved, working (leased now) and the record."""
    from .models import Lease, Unit
    from .desk import live_lease
    rows = db.execute(select(Problem.id, Problem.status, Problem.resolved_by_contribution_id)
                      .where(TARGET, public(db).problem)).all()
    leased = set(db.scalars(select(Unit.ref).join(Lease, Lease.unit_id == Unit.id).where(
        Unit.kind == "problem", live_lease(), Unit.ref.like(PREFIX + "%"))))
    out: dict[str, dict] = {f["id"]: {"family": f, "total": 0, "done": 0, "working": 0, "record": None}
                            for f in families()}
    winners: dict[str, list[int]] = {}
    for pid, status, cid in rows:
        fid = split_id(pid)[0]
        if fid not in out:
            continue
        o = out[fid]
        o["total"] += 1
        if status == "resolved":
            o["done"] += 1
            if cid:
                winners.setdefault(fid, []).append(cid)
        elif pid in leased:
            o["working"] += 1
    for fid, cids in winners.items():
        rec = (out[fid]["family"].get("record") or {})
        name, best = rec.get("output"), rec.get("best", "min")
        if not name:
            continue
        cands = []
        for co in db.scalars(select(Contribution).where(Contribution.id.in_(cids), public(db).contribution)):
            v = _float(output_value(co, name))
            if v is not None and v > 0:
                cands.append((v, co))
        if cands:
            v, co = (min if best == "min" else max)(cands, key=lambda t: t[0])
            out[fid]["record"] = {"value": v, "contribution": co, "contributor": co.contributor,
                                  "star": star(split_id(co.problem_id)[1])}
    return out


def totals(db: Session) -> dict:
    query = select(func.count()).select_from(Problem).where(TARGET, public(db).problem)
    n = db.scalar(query) or 0
    done = db.scalar(query.where(Problem.status == "resolved")) or 0
    return {"total": n, "done": done, "open": n - done, "stars": len(stars())}


def star_tasks(db: Session, sid: str) -> list[dict]:
    """The tasks of one star, in family order, with state and first-by credit."""
    from sqlalchemy.orm import joinedload, load_only
    from .firsts import _ranked
    sid = str(sid)
    by_id = {task_id(fam["id"], sid): fam for fam in families()}
    if not by_id:
        return []
    # Exact primary keys avoid scanning all task IDs for a matching suffix. Join the first
    # credit here to keep the query count constant even for a fully completed star.
    ids = list(by_id)
    firsts = _ranked(db, problem_ids=ids).subquery()
    query = (select(Problem, Contribution, firsts.c.at)
             .outerjoin(firsts, firsts.c.problem_id == Problem.id)
             .outerjoin(Contribution, Contribution.id == firsts.c.contribution_id)
             .options(load_only(Problem.id, Problem.status, Problem.score, Problem.difficulty,
                                Problem.done_when, Problem.proposed_by_id),
                      joinedload(Contribution.contributor).load_only(Contributor.handle, Contributor.github_login))
             .where(public(db).problem, Problem.id.in_(ids)))
    rows = {}
    for problem, credit, when in db.execute(query):
        first = {"contribution": credit, "contributor": credit.contributor, "when": when} if credit else None
        rows[problem.id] = {"family": by_id[problem.id], "problem": problem, "first": first}
    return [rows[pid] for pid in ids if pid in rows]


def leaders(db: Session, limit: int = 10) -> list[tuple[Contributor, int]]:
    """Contributors by number of per-star tasks they searched first."""
    from .firsts import leaders as first_leaders
    return first_leaders(db, limit=limit, targets=True)
