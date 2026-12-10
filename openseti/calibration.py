"""Blind calibration of vetting: would the system recognise what it is looking at?

When a search's candidates go to vetting, a few extra candidates with known answers are mixed in, unmarked
(about 5%, at most 20 per search). They come from seed/vet_calibration.yaml: well-documented sources of the same
kind of data (a catalogued eclipsing binary, a known instrumental artefact), dressed in the same fields as the
search's own candidates. Their vet units look and behave like the others. Each vetter is graded against the known
answer instead of against the other vetter, which feeds the usual credit and reputation; the calibration results
never enter the search's vetting table. GET /api/v1/calibration reports the measured accuracy with a 95% interval.

A calibration case must test vetting, not catalogue lookup. If a known source's position were combined with an
event (time, depth, duration, colour...) borrowed from another star, a vetter could answer "known-astrophysical"
from the catalogue alone although the known variability does not explain that event. So measurements are never
borrowed. There are three kinds of entry (see the header of seed/vet_calibration.yaml):

- intact: the entry carries `measurements`, the real measured event of that source in that data; every measurement
  field of the dressed candidate comes from the entry itself.
- identity-only: no `measurements`; used only for searches whose candidates carry nothing but identity fields
  (id, position, identifiers, shard, galactic coordinates). See usable().
- injected: `injected: true`, `accept: [unexplained]`; a known variable with an extra event planted in its real light
  curve, the planted event in `measurements`. Naming the variable star does not make the answer right.
"""
from __future__ import annotations

import math
import random
from datetime import timedelta

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .credit import grade, settle
from .models import Answer, Contributor, Search, Unit
from .vetting import VERDICTS

RATE = 0.05
DISCLOSURE_DELAY = timedelta(days=7)
MAX_PER_SEARCH = 20
_CACHE: dict = {"mtime": None, "items": []}
_rng = random.SystemRandom()


def pool() -> list[dict]:
    f = config.settings.seed_dir / "vet_calibration.yaml"
    if not f.exists():
        return []
    m = f.stat().st_mtime
    if _CACHE["mtime"] != m:
        items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("calibration") or []
        ok = []
        for x in items:
            if not isinstance(x, dict):
                continue
            accept = x.get("accept") or ([x.get("expected")] if x.get("expected") else [])
            meas = x.get("measurements")
            if meas is not None and not (isinstance(meas, dict) and meas):
                continue   # a measurements block must name at least one field
            if x.get("injected") and (not meas or accept != ["unexplained"]):
                continue   # an injected event needs its measurements, and only 'unexplained' is right
            if (x.get("id") and isinstance(x.get("candidate"), dict) and accept
                    and all(v in VERDICTS for v in accept) and isinstance(x.get("match"), list) and x["match"]):
                ok.append({**x, "accept": accept, "kind": case_kind(x)})
        _CACHE.update(mtime=m, items=ok)
    return _CACHE["items"]


def _matches(s: Search, entry: dict) -> bool:
    ds = s.dataset or {}
    hay = " ".join(str(v) for v in (ds.get("name"), ds.get("url"), ds.get("version"), s.title, s.tier)).lower()
    return any(str(m).lower() in hay for m in entry["match"])


_ID_KEYS = ("source_id", "designation", "objid", "obj_id", "gaia_id", "tic", "tic_id", "kic", "epic", "name")
_GAL_KEYS = {"l": 0, "glon": 0, "gal_l": 0, "b": 1, "glat": 1, "gal_b": 1}
KINDS = ("intact", "identity-only", "injected")


def case_kind(entry: dict) -> str:
    """'injected', 'intact' (the entry carries its own measured event) or 'identity-only'."""
    if entry.get("injected"):
        return "injected"
    return "intact" if entry.get("measurements") else "identity-only"


def _is_identity(k: str) -> bool:
    """Fields that say which object a candidate is and where, not what was measured: these are dressed from the
    entry's identity (or recomputed), never treated as an event measurement."""
    return k in ("id", "ra", "dec", "shard") or k in _GAL_KEYS or k in _ID_KEYS or k.endswith("_id")


def _measurement_fields(cands: list[dict]) -> set[str]:
    return {k for c in cands for k in c if not _is_identity(k)}


def usable(entry: dict, real: list[dict]) -> bool:
    """May this entry be mixed into a search whose candidates are `real`?

    Entries with measurements (intact or injected) always may: every measurement comes from the entry. An
    identity-only entry may only when the search's candidates carry no measurement fields at all (only id,
    position, identifiers, shard and galactic coordinates). Otherwise its event fields would have to be borrowed
    from another star, and a vetter could then answer from the catalogue alone; such entries are skipped."""
    return bool(entry.get("measurements")) or not _measurement_fields(real)


def _like(value, taken: set):
    """A fresh value shaped like a real id: the last run of digits (or, without digits, of letters) is redrawn,
    so prefixes such as 'gaia_dr4:' stay as they are. Never equal to an id in taken."""
    import re
    for _ in range(50):
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            n = len(str(abs(value)))
            new = _rng.randrange(10 ** (n - 1), 10 ** n) if n > 1 else _rng.randrange(10)
        else:
            text = str(value)
            runs = list(re.finditer(r"\d+", text)) or list(re.finditer(r"[A-Za-z]+", text))
            if not runs:
                return f"{text}{_rng.randrange(10)}"
            m = runs[-1]
            pool_ = "0123456789" if m.group().isdigit() else "abcdefghijklmnopqrstuvwxyz"
            mid = "".join(_rng.choice(pool_) for _ in m.group())
            if m.group().isupper():
                mid = mid.upper()
            new = text[:m.start()] + mid + text[m.end():]
            if isinstance(value, float):
                try:
                    new = float(new)
                except ValueError:
                    pass
        if str(new) not in taken:
            return new
    return value


def _coerce(value, like):
    """Give a known value the type the search's own candidates use: 'gaia_dr4:3409...' becomes the integer
    3409... when the search lists source_id as a number, and a number becomes text when it lists text."""
    import re
    if isinstance(like, int) and not isinstance(like, bool) and isinstance(value, str):
        runs = re.findall(r"\d+", value)
        return int(runs[-1]) if runs else value
    if isinstance(like, str) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


def _galactic(ra: float, dec: float) -> tuple[float, float]:
    """Galactic l, b (degrees) from ICRS ra, dec (IAU 1958 pole, adequate for matching a field's shape)."""
    ra_gp, dec_gp, l_ncp = math.radians(192.85948), math.radians(27.12825), math.radians(122.93192)
    r, d = math.radians(ra), math.radians(dec)
    sb = math.sin(d) * math.sin(dec_gp) + math.cos(d) * math.cos(dec_gp) * math.cos(r - ra_gp)
    b = math.asin(max(-1.0, min(1.0, sb)))
    y = math.cos(d) * math.sin(r - ra_gp)
    x = math.sin(d) * math.cos(dec_gp) - math.cos(d) * math.sin(dec_gp) * math.cos(r - ra_gp)
    return math.degrees(l_ncp - math.atan2(y, x)) % 360.0, math.degrees(b)


def _nearest(real: list[dict], ra: float, dec: float) -> dict:
    from .candidates import separation_arcsec

    def sep(c):
        try:
            return separation_arcsec(float(c["ra"]), float(c["dec"]), ra, dec)
        except (KeyError, TypeError, ValueError):
            return float("inf")
    return min(real, key=sep)


def _dress(entry: dict, real: list[dict]) -> dict | None:
    """The known source in the clothes of a randomly chosen real candidate: the same fields in the same order.

    Identity fields: position and identifiers from the entry's `candidate`; identifiers are never borrowed from
    another candidate (they would be duplicates a lookup exposes) and are left empty when the entry has none; the
    shard is that of the nearest real candidate; galactic coordinates are computed.
    Measurement fields (everything else): only from the entry itself (`measurements`, else `candidate`), never
    from another candidate. The template is drawn among real candidates whose measurement fields the entry covers
    entirely; None if there is none, if the entry may not be used here (usable()), or if the search's candidates
    carry no position (a vetter could not find the known source)."""
    known = entry["candidate"]
    if not usable(entry, real) or known.get("ra") is None or known.get("dec") is None:
        return None
    own = {**{k: v for k, v in known.items() if not _is_identity(k)}, **(entry.get("measurements") or {})}
    fits = [c for c in real if "ra" in c and "dec" in c and _measurement_fields([c]) <= own.keys()]
    if not fits:
        return None
    template = _rng.choice(fits)
    ra, dec = float(known["ra"]), float(known["dec"])
    taken = {str(c.get("id")) for c in real}
    out = {}
    for k in template:
        if k == "id":
            out[k] = _like(template["id"], taken)
        elif k == "shard":
            out[k] = _nearest(real, ra, dec).get("shard")
        elif k in _GAL_KEYS:
            out[k] = round(_galactic(ra, dec)[_GAL_KEYS[k]], 6)
        elif _is_identity(k):   # ra, dec and catalogue identifiers
            out[k] = _coerce(known[k], template[k]) if k in known else None
        else:
            out[k] = _coerce(own[k], template[k])
    return out


def calibration_candidates(s: Search, real: list[dict], k: int | None = None, exclude: set | None = None) -> list[dict]:
    """Up to k known cases dressed like the candidates in real (default: about RATE of them, at least one, at most
    MAX_PER_SEARCH). exclude: pool entry ids this search already holds."""
    if not real:
        return []
    matches = [e for e in pool() if _matches(s, e) and usable(e, real) and e["id"] not in (exclude or set())]
    if k is None:
        k = max(1, math.ceil(len(real) * RATE))
    k = max(0, min(len(matches), MAX_PER_SEARCH, k))
    out = []
    for e in _rng.sample(matches, k):
        cand = _dress(e, real)
        if cand is not None:
            out.append({"key": {"id": e["id"], "accept": e["accept"], "identified_as": e.get("identified_as"),
                                "kind": e.get("kind") or case_kind(e)},
                        "candidate": cand})
    return out


def grade_calibration(db: Session, c: Contributor, u: Unit, s: Search, mine: Answer) -> dict:
    """A calibration unit behaves exactly like a real vet unit (same consensus rule, same replies, same held
    credit until it closes); only the grading differs: each vetter is graded against the known answer."""
    from .desk import _consensus, _voters
    from .models import utcnow
    from .vetting import compare_vet, vet_settled
    from .vetting import needs_second
    key = u.payload["calibration"]
    answers = db.scalars(select(Answer).where(Answer.unit_id == u.id).order_by(Answer.id)).all()
    voters = _voters(db, u)   # the same rule as a real unit
    if len(voters) == 1 and len(answers) == 1 and u.answers_needed <= 1:
        if needs_second(u, voters):
            u.answers_needed = 2
            return {"status": "waiting_for_more_answers"}
        a = answers[0]
        a.agreed = a.payload.get("verdict") in key["accept"]
        settle(db, f"vet:{u.ref}", a.contributor_id, True)   # paid like a single real vet, so the ledger is alike
        u.status, u.closed_at = "closed", utcnow()
        # A real single vet is not graded, so grading this one now would show in the vetter's public accuracy;
        # it is graded after the disclosure delay instead (grade_due).
        u.result = {"status": "consensus", "verdict": a.payload["verdict"],
                    "identified_as": a.payload.get("identified_as"), "vetters": 1, "_calibration": key["id"],
                    "_grade_due": True}
        vet_settled(db, u, None)
        return {"status": "settled"}
    pair = _consensus(db, u, compare_vet)
    if pair is None and len(answers) < u.max_answers:
        if len(answers) >= u.answers_needed:
            u.answers_needed = min(u.max_answers, len(answers) + 1)
        return {"status": "waiting_for_more_answers"}
    for a in answers:
        if a.agreed is None:
            a.agreed = a.payload.get("verdict") in key["accept"]
            grade(a.contributor, a.agreed)
            settle(db, f"vet:{u.ref}", a.contributor_id, a.agreed)
    u.status, u.closed_at = "closed", utcnow()
    hidden = {"_calibration": key["id"]}
    if pair is None:
        u.result = {"status": "no_consensus", **hidden}
    else:
        first = pair[0]
        u.result = {"status": "consensus", "verdict": first.payload["verdict"],
                    "identified_as": first.payload.get("identified_as"), **hidden}
    vet_settled(db, u, None)
    if pair is None:
        return {"status": "no_consensus"}
    return {"status": "consensus", "agreed": compare_vet(pair[0].payload, mine.payload)}   # as for a real unit


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)


def calibration_stats(db: Session) -> dict:
    from .models import utcnow
    rows = db.execute(select(Unit.payload, Answer.agreed, Answer.payload, Contributor.handle)
                      .join(Answer, Answer.unit_id == Unit.id).join(Contributor, Contributor.id == Answer.contributor_id)
                      .where(Unit.kind == "vet", Answer.agreed.is_not(None), Unit.status == "closed",
                             Unit.closed_at < utcnow() - DISCLOSURE_DELAY)).all()
    cal = [(up["calibration"], ok, ap.get("verdict"), name) for up, ok, ap, name in rows if (up or {}).get("calibration")]
    n, k = len(cal), sum(1 for _, ok, _, _ in cal if ok)
    by_class: dict[str, dict] = {}
    for key, ok, verdict, _ in cal:
        b = by_class.setdefault("/".join(key["accept"]), {"answers": 0, "correct": 0, "called_unexplained": 0})
        b["answers"] += 1
        b["correct"] += bool(ok)
        b["called_unexplained"] += verdict == "unexplained"
    # Per kind of case. Units opened before kinds existed carry no kind; their measurements were borrowed from
    # other candidates, so they are reported apart as 'legacy' rather than mixed into the three kinds.
    by_type: dict[str, dict] = {t: {"answers": 0, "correct": 0} for t in KINDS}
    for key, ok, verdict, _ in cal:
        b = by_type.setdefault(key.get("kind") or "legacy", {"answers": 0, "correct": 0})
        b["answers"] += 1
        b["correct"] += bool(ok)
        if key.get("kind") == "injected":
            b["dismissed_known_astrophysical"] = b.get("dismissed_known_astrophysical", 0) + (
                verdict == "known-astrophysical")
            b["dismissed_artefact"] = b.get("dismissed_artefact", 0) + (verdict == "artefact")
    for t, b in by_type.items():
        b["accuracy"] = round(b["correct"] / b["answers"], 4) if b["answers"] else None
        b["interval_95"] = wilson(b["correct"], b["answers"])
        if t == "injected":
            d = b.setdefault("dismissed_known_astrophysical", 0) + b.setdefault("dismissed_artefact", 0)
            b["dismissed"] = d
            b["dismissal_rate"] = round(d / b["answers"], 4) if b["answers"] else None
            b["dismissal_interval_95"] = wilson(d, b["answers"])
    return {"answers": n, "correct": k, "accuracy": round(k / n, 4) if n else None, "interval_95": wilson(k, n),
            "false_unexplained": sum(1 for key, _, verdict, _ in cal
                                     if verdict == "unexplained" and "unexplained" not in key["accept"]),
            "by_known_class": by_class, "by_case_type": by_type, "pool_size": len(pool()),
            "pool_by_case_type": {t: sum(1 for e in pool() if e.get("kind") == t) for t in KINDS},
            "delay_days": DISCLOSURE_DELAY.days,
            "note": (f"Counts include only calibration units closed more than {DISCLOSURE_DELAY.days} days ago, so "
                     "the numbers cannot be used to tell which recent unit was a calibration unit. by_case_type "
                     "splits intact cases (the source's own measured event), identity-only cases (searches whose "
                     "candidates carry no measurements) and injected cases (an extra event planted in a known "
                     "variable; only 'unexplained' is right, and 'dismissed' counts answers that called it "
                     "known-astrophysical or artefact).")}


def grade_due(db: Session) -> int:
    """Grade the single-vetter calibration answers whose units closed more than DISCLOSURE_DELAY ago."""
    from .models import utcnow
    n = 0
    cutoff = utcnow() - DISCLOSURE_DELAY
    for u in db.scalars(select(Unit).where(Unit.kind == "vet", Unit.status == "closed", Unit.closed_at < cutoff)):
        if not (u.result or {}).get("_grade_due"):
            continue
        for a in db.scalars(select(Answer).where(Answer.unit_id == u.id)):
            if a.agreed is not None:
                grade(a.contributor, a.agreed)
                n += 1
        u.result = {k: v for k, v in u.result.items() if k != "_grade_due"}
    return n
