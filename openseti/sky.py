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
        key = star.get("common_name")
        f = star_fields(star)
        dots.append({"id": sid, "name": NAMES.get(key, f["name"]), "dist": f"{dist:.2f}",
                     "ly": f"{dist * 3.26156:.2f}", "type": f["sptype"], "x": x, "y": y,
                     "r": round(max(1.1, min(4.4, 0.64 + 7.4 / dist)), 2),
                     "order": FEATURED.index(key) if key in FEATURED else len(FEATURED)})
    dots.sort(key=lambda s: (s["order"], float(s["dist"])))
    return {"stars": dots, "featured": [s for s in dots if s["order"] < len(FEATURED)],
            "rings": [round(RADIUS * math.sin(math.radians(v) / 2), 2) for v in (30, 60, 90, 120, 150)]}
