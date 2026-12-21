"""Evidence for public research checks. A review is never inferred from acceptance."""
from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import func, select

from . import config
from .contracts import NEGATIVE, POSITIVE, SETTLED_POSITIVE, outputs_match
from .models import Contribution, Contributor, Review, Verification, utcnow
from .visibility import public

MODES = {"rerun": "Same-code re-run", "replication": "Independent replication",
         "robustness": "Robustness test"}
REASONS = {"method": "Method or assumptions", "data": "Data selection or provenance",
           "calculation": "Calculation", "evidence": "Evidence or interpretation",
           "citations": "Sources or citations", "documentation": "Reproduction instructions"}
RUNTIME = {"language": "Python", "version": "3.12.4", "packages": {"numpy": "2.0.0"}}
GUIDE = {
    "runtime": RUNTIME,
    "modes": MODES,
    "procedure": [
        "Use an eligible problem lease on the same question or a follow-up investigation citing the source.",
        "Submit a result, negative or analysis. Include runtime, verification, and the original output names with your values.",
        "For rerun identify the identical commit or source file hash. For replication use new code. "
        "For robustness vary an assumption and explain why. Record fixed assumptions too.",
        "Use a public repository with full commit or attach a source file. Never execute untrusted code on your host.",
        "State any differences, including a null or mismatch. The desk compares with the original tolerances. "
        "A separate reviewer checks provenance and the interpretation before the comparison counts.",
    ],
    "verification": {"source_id": 42, "mode": "replication",
                     "assumptions": "Same timestamps and threshold. Replaced phase sampling with exact integration.",
                     "implementation": "Independent interval intersection in Python using the published schedule."},
    "source_sha256": "For file-based checks add verification.source_sha256 with the SHA-256 of your attached script.",
    "changed": "Required for robustness. Set verification.changed to the old and new parameter or selection.",
    "revision_categories": REASONS,
}

_VERSION = re.compile(r"[0-9]+(?:[.][0-9]+)+(?:[a-zA-Z0-9.+_-]{0,44})")
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+#-]{0,69}")


def runtime(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != set(RUNTIME):
        raise ValueError("runtime needs language, version and packages. See /api/v1/verification/guide")
    lang, version, packages = raw["language"], raw["version"], raw["packages"]
    if not (isinstance(lang, str) and _NAME.fullmatch(lang) and isinstance(version, str)
            and len(version) <= 64 and _VERSION.fullmatch(version)):
        raise ValueError("Pin a language and exact interpreter version")
    if not isinstance(packages, dict) or len(packages) > 150 or not all(
            isinstance(k, str) and _NAME.fullmatch(k) and isinstance(v, str) and len(v) <= 64
            and _VERSION.fullmatch(v) for k, v in packages.items()):
        raise ValueError("Pin packages as a name to exact version map, or {} for standard library only")
    return {"language": lang, "version": version, "packages": dict(sorted(packages.items()))}


def conflict(db, person, other_id):
    if person.id == other_id:
        return True
    if config.settings.ip_independence and person.register_ip:
        return db.get(Contributor, other_id).register_ip == person.register_ip
    return False


def validate(db, worker, report, lead, raw):
    """Validate before storing the link. Never take a client's claim of a match."""
    if not isinstance(raw, dict) or type(raw.get("source_id")) is not int or not 0 < raw["source_id"] < 2**31:
        raise ValueError("verification.source_id must be a positive contribution number")
    mode = raw.get("mode")
    if not isinstance(mode, str) or mode not in MODES or report.kind not in ("analysis", "result", "negative"):
        raise ValueError("Use rerun, replication or robustness on an analysis, result or negative")
    source = db.get(Contribution, raw["source_id"])
    if (not source or source.status not in SETTLED_POSITIVE | {"revise"} or public(db).hides(source)
            or source.contributor.is_banned or not source.outputs or source.id == report.id
            or (report.problem_id != source.problem_id and not (lead and source.id in lead.sources))):
        raise ValueError("Choose a public reviewed source with declared outputs on this question or its linked investigation")
    if (source.meta or {}).get("revised_by"):
        raise ValueError("Check the latest revision of this source")
    if conflict(db, worker, source.contributor_id):
        raise ValueError("An independent contributor must check this work")
    if not (report.meta or {}).get("runtime"):
        raise ValueError("A verification needs a pinned runtime")
    for key in ("assumptions", "implementation"):
        if not isinstance(raw.get(key), str) or not 20 <= len(raw[key].strip()) <= 1500:
            raise ValueError(f"verification.{key} must describe the comparison in 20-1500 characters")
    original = {f["sha256"] for f in source.files or []}
    sha = raw.get("source_sha256")
    if sha is not None:
        if not any(f["sha256"] == sha and f["name"].lower().endswith(
                (".py", ".r", ".jl", ".cpp", ".c", ".rs", ".js", ".ipynb", ".f90", ".m", ".sql", ".go", ".java"))
                   for f in report.files or []):
            raise ValueError("source_sha256 must identify an attached source file")
        same = sha in original
    else:
        if not report.code_url or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", report.commit or ""):
            raise ValueError("Provide an attached source_sha256 or a code_url with full commit")
        same = bool(source.commit and report.commit.startswith(source.commit))
        if mode == "rerun" and (source.code_url != report.code_url or source.commit != report.commit):
            raise ValueError("Same-code checks require the exact original repository and full commit")
    if mode == "rerun" and not same:
        raise ValueError("A same-code re-run must use the original source")
    if mode == "replication" and (same or (source.commit and report.commit and report.commit.startswith(source.commit))):
        raise ValueError("Independent replication requires a different implementation")
    if mode == "robustness" and not (isinstance(raw.get("changed"), str) and 10 <= len(raw["changed"].strip()) <= 500):
        raise ValueError("Specify the altered parameter and its previous and new values in verification.changed")
    if not {o["name"] for o in source.outputs}.issubset({o["name"] for o in report.outputs}):
        raise ValueError("Report every original output by name, including disagreements")
    matched = outputs_match(source.outputs, report.outputs)
    report.uses = list(dict.fromkeys([*report.uses, source.id]))
    report.meta = {**report.meta, "verification": {
        "source_id": source.id, "mode": mode, "matched": matched,
        "differences": [o["name"] for o in source.outputs if not outputs_match([o], report.outputs)],
        **({"changed": raw["changed"].strip()} if mode == "robustness" else {}),
        "implementation": raw["implementation"].strip(), "assumptions": raw["assumptions"].strip(),
        **({"source_sha256": sha} if sha else {})}}
    db.add(Verification(report_id=report.id, source_id=source.id, mode=mode, matched=matched))


def revision(c):
    """Never expose comments or reviewer identity through the public reason."""
    if c.status not in ("revise", "not-reproduced"):
        return None
    reasons = []
    for r in c.reviews:
        if (r.checks or {}).get("audit"):
            continue
        if r.kind == "reproduce":
            if not r.reproduced:
                reasons.append("Re-run could not complete")
            elif r.outputs_match is False:
                names = [o["name"] for o in c.outputs if outputs_match([o], r.outputs) is False]
                reasons.append("Re-run mismatch" + (" on " + ", ".join(names) if names else ""))
        elif r.kind == "review" and r.verdict in NEGATIVE:
            reasons.append(REASONS.get((r.checks or {}).get("category"), "Referee objection"))
    if (c.citation_check or {}).get("ok") is False:
        reasons.append("Unresolved citations")
    return " · ".join(dict.fromkeys(reasons)) or "Revision requested"


def wait_sample(db):
    """First referee reports in the last 30 days, including open waits as right-censored data."""
    now = utcnow()
    first = select(Review.contribution_id, func.min(Review.created_at).label("done")).where(
        Review.kind == "review", Review.checks["audit"].as_boolean().is_not(True)
    ).group_by(Review.contribution_id).subquery()
    rows = db.execute(select(Contribution.created_at, first.c.done).outerjoin(
        first, first.c.contribution_id == Contribution.id).where(public(db).contribution,
        Contribution.status != "withdrawn", Contribution.created_at >= now - timedelta(days=30))
        .order_by(Contribution.id.desc()).limit(2000))
    return sorted((max(0, ((done or now) - start).total_seconds()), done is None) for start, done in rows)


def remaining(sample, age):
    # Kaplan-Meier median conditional on having already waited this long. At ties count events first.
    eligible = [(duration, pending) for duration, pending in sample if duration >= age]
    if sum(not pending for _, pending in eligible) < 5:
        return None
    survival = 1.0
    for i, (duration, pending) in enumerate(eligible):
        if not pending:
            survival *= 1 - 1 / (len(eligible) - i)
            if survival <= 0.500000001:
                return max(1, round((duration - age) / 3600))
    return None


def records(db, ids):
    """Batch-load compact evidence without pulling comments or report bodies into lists."""
    if not ids:
        return {}
    visible = public(db)
    rows = db.execute(select(Contribution.id, Contribution.status, Contribution.created_at).where(
        Contribution.id.in_(ids), visible.contribution, Contribution.status != "withdrawn"))
    batch = list(rows)
    evidence = {row.id: {"peer": None, **dict.fromkeys(MODES), "comparisons": [], "wait": None}
               for row in batch}
    if not evidence:
        return {}
    checks = db.execute(select(Review.contribution_id, Review.kind, Review.verdict, Review.reproduced,
                               Review.outputs_match).where(Review.contribution_id.in_(list(evidence)),
                               Review.checks["audit"].as_boolean().is_not(True)))
    first = set()
    states = {r.id: r.status for r in batch}
    for check in checks:
        item = evidence[check.contribution_id]
        if check.kind == "review":
            first.add(check.contribution_id)
        # No verdicts from open blind cases. A category on a settled revision is public.
        if states[check.contribution_id] in ("submitted", "contested"):
            continue
        if check.kind == "review":
            item["peer"] = "passed" if check.verdict in POSITIVE else "revision"
        elif check.kind == "reproduce":
            item["rerun"] = ("failed" if not check.reproduced else "matched" if check.outputs_match is True
                             else "mismatch" if check.outputs_match is False else "ran")
    if any(r.status == "submitted" for r in batch):
        sample = wait_sample(db)
        for row in batch:
            if row.status == "submitted":
                age = max(0, (utcnow() - row.created_at).total_seconds())
                evidence[row.id]["wait"] = {"age_hours": int(age // 3600),
                    "stage": "remaining checks" if row.id in first else "first review",
                    "hours": None if row.id in first else remaining(sample, age)}
    reports = db.execute(select(Verification, Contribution.status, Contributor.github_login, Contributor.handle,
                                Contribution.created_at).join(Contribution, Contribution.id == Verification.report_id)
                         .join(Contributor, Contributor.id == Contribution.contributor_id)
                         .where(Verification.source_id.in_(list(evidence)), visible.contribution,
                                Contribution.status != "withdrawn", Contributor.is_banned.is_(False))
                         .order_by(Verification.report_id))
    for link, status, login, handle, created in reports:
        item = evidence[link.source_id]
        item["comparisons"].append({"id": link.report_id, "mode": link.mode, "matched": link.matched,
                                    "status": status, "author": login or handle, "date": created.date().isoformat()})
        if status in SETTLED_POSITIVE:
            verdict = "matched" if link.matched else "mismatch"
            old = item[link.mode]
            item[link.mode] = verdict if old in (None, verdict) else "mixed"
    return evidence


def detail(db, c):
    data = records(db, [c.id]).get(c.id)
    if not data or c.contributor.is_banned:
        return {}
    data.update(reason=revision(c), runtime=(c.meta or {}).get("runtime"))
    for key in ("revision_of", "revised_by", "verification"):
        value = (c.meta or {}).get(key)
        if value:
            other = db.get(Contribution, value["source_id"] if key == "verification" else value)
            if other and not public(db).hides(other) and other.status != "withdrawn" and not other.contributor.is_banned:
                data[key] = value
    return data
