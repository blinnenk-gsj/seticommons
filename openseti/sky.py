"""A small all-sky finding chart made directly from the target catalogue.

South-polar Lambert azimuthal equal-area projection. Zero hours points up,
RA increases clockwise. Distance sets the marker size, not its location.
The projected catalogue is cached and cleared with the rest of the star list.
"""
from __future__ import annotations

from functools import lru_cache
import math

CX, CY, RADIUS = 320, 264, 222
NAMES = {"Proxima Cen": "Proxima Centauri", "CN Leo": "Wolf 359", "eps Eri": "ε Eridani", "tau Cet": "τ Ceti"}
FEATURED = ("Proxima Cen", "Barnard's Star", "Sirius B", "tau Cet", "eps Eri", "CN Leo", "Luhman 16A")


def project(ra: float, dec: float) -> tuple[float, float]:
    angle = math.radians(ra)
    r = RADIUS * math.sin(math.radians(90 + dec) / 2)
    return round(CX + r * math.sin(angle), 2), round(CY - r * math.cos(angle), 2)


def hammer(ra: float, dec: float) -> tuple[float, float]:
    """All-sky Hammer projection, centred on 12h. East is left, north is up."""
    lon, lat = math.radians(180 - ra) / 2, math.radians(dec)
    d = math.sqrt(1 + math.cos(lat) * math.cos(lon))
    return (round(340 + 312 * math.cos(lat) * math.sin(lon) / d, 2),
            round(174 - 156 * math.sin(lat) / d, 2))


@lru_cache(maxsize=1)
def graticule() -> str:
    """Use the same transformation for the lines and for the catalogue points."""
    def line(pairs):
        return "M" + " ".join(f"{x:g},{y:g}" for x, y in (hammer(ra, dec) for ra, dec in pairs))
    meridians = [line((ra, dec) for dec in range(-90, 91, 5)) for ra in range(30, 360, 30)]
    parallels = [line((ra, dec) for ra in range(0, 361, 5)) for dec in (-60, -30, 30, 60)]
    return "".join(meridians + parallels)


@lru_cache(maxsize=1)
def chart() -> dict:
    from .targets import stars, star_fields

    dots = []
    for sid, star in stars().items():
        try:
            ra, dec = float(star["ra"]), float(star["dec"])
            dist = float(star["distance_pc"])
        except (ValueError, KeyError, TypeError):
            continue
        if not (0 <= ra <= 360 and -90 <= dec <= 90 and 0 < dist < math.inf):
            continue
        x, y = project(ra, dec)
        hx, hy = hammer(ra, dec)
        key = star.get("common_name")
        f = star_fields(star)
        dots.append({"id": sid, "name": NAMES.get(key, f["name"]), "dist": f"{dist:.2f}", "hx": hx, "hy": hy,
                     "ly": f"{dist * 3.26156:.2f}", "type": f["sptype"], "x": x, "y": y,
                     "r": round(max(1.1, min(4.4, 0.64 + 7.4 / dist)), 2),
                     "order": FEATURED.index(key) if key in FEATURED else len(FEATURED)})
    dots.sort(key=lambda s: (s["order"], float(s["dist"])))
    return {"stars": dots, "featured": [s for s in dots if s["order"] < len(FEATURED)],
            "rings": [round(RADIUS * math.sin(math.radians(v) / 2), 2) for v in (30, 60, 90, 120, 150)]}


def survey_map(db) -> dict:
    """Join the fixed sky positions to published table matches and the public research record.

    The ledger describes possible identities, not the results of the observations. A
    marker for volunteer work means a public report exists, regardless of verification.
    """
    from collections import Counter
    from sqlalchemy import select
    from . import targets
    from .contracts import SETTLED_POSITIVE
    from .models import Contribution, Contributor, Problem
    from .visibility import public

    reports, latest = Counter(), {}
    rows = (select(Contribution.problem_id, Contribution.id).join(Contribution.problem)
            .join(Contribution.contributor).where(
                targets.TARGET, Problem.proposed_by_id.is_(None), public(db).problem,
                public(db).contribution, Contributor.is_banned.is_(False),
                Contribution.status.in_(SETTLED_POSITIVE | {"submitted"}))
            .order_by(Contribution.created_at.desc(), Contribution.id.desc()))
    for pid, cid in db.execute(rows):
        sid = targets.split_id(pid)[1]
        reports[sid] += 1
        latest.setdefault(sid, cid)
    radio = set(db.scalars(select(Problem.id).where(
        Problem.id.like("t-radio-%"), Problem.proposed_by_id.is_(None),
        Problem.status.in_(("open", "resolved", "closed")), public(db).problem)))
    dots = []
    for s in chart()["stars"]:
        sid = s["id"]
        record = targets.radio_record(sid) if targets.task_id("radio", sid) in radio else None
        dots.append({**s, "reports": reports[sid], "latest": latest.get(sid), "match": record["status"] if record else "",
                     "entries": len(record["rows"]) if record else 0})
    return {"stars": dots, "grid": graticule(), "reported": sum(s["reports"] > 0 for s in dots),
            "has_radio": any(s["match"] for s in dots)}


MAP_LY = 32.7   # 10 parsecs, the edge of the homepage globe


def space(db) -> list[list]:
    """[id, name, x, y, z, distance, type, temperature, public reports] for every star on the homepage globe."""
    from .targets import stars
    rows = []
    for dot in survey_map(db)["stars"]:
        if float(dot["ly"]) > MAP_LY:
            continue
        star = stars()[dot["id"]]
        ra, dec, ly = math.radians(float(star["ra"])), math.radians(float(star["dec"])), float(dot["ly"])
        rows.append([dot["id"], dot["name"], round(ly * math.cos(dec) * math.cos(ra), 2),
                     round(ly * math.cos(dec) * math.sin(ra), 2), round(ly * math.sin(dec), 2), ly, dot["type"],
                     round(float(star.get("teff") or 3000)), dot["reports"]])
    return rows
