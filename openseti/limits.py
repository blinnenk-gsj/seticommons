"""Limits in common units.

A search write-up states what it ruled out as one or more structured limits, in the units of its regime, so that
limits from different searches can be listed, compared and stacked without re-reading the papers. A limit is
the contributor's claim; it counts once the contribution passes review.
"""
from __future__ import annotations

import math
import re
from typing import Any

# regime -> what is limited and the units accepted for it
REGIMES: dict[str, dict[str, Any]] = {
    "radio-narrowband": {"quantity": "EIRP of a narrowband transmitter", "units": ["W"],
                         "band_unit": "GHz", "example": "EIRP < 4e12 W at 1.1-1.9 GHz toward 1327 stars within 50 pc"},
    "radio-broadband": {"quantity": "EIRP or flux density of a pulsed or broadband signal", "units": ["W", "Jy", "Jy ms"],
                        "band_unit": "GHz", "example": "fluence < 2 Jy ms for 1-10 ms pulses at 0.1-0.2 GHz"},
    "optical-pulse": {"quantity": "photon fluence of a short laser pulse at Earth", "units": ["photons m^-2"],
                      "band_unit": "nm", "example": "< 70 photons m^-2 per pulse of < 50 ns at 350-950 nm"},
    "optical-continuous": {"quantity": "power of a continuous laser line", "units": ["W"], "band_unit": "nm",
                           "example": "laser power < 1e7 W in a 0.1 nm line at 380-950 nm, 10 m aperture"},
    "transit": {"quantity": "depth or occurrence of artificial transits", "units": ["fraction", "per star"],
                "band_unit": "nm", "example": "occurrence < 1e-4 per star for non-periodic dips deeper than 1%"},
    "catalogue-anomaly": {"quantity": "occurrence of a pre-registered anomaly", "units": ["per star", "per source"],
                          "band_unit": None, "example": "< 3e-6 per star for G-scatter outliers above 8 sigma"},
    "waste-heat": {"quantity": "fraction gamma of a star's light re-emitted as heat at a stated temperature",
                   "units": ["fraction"], "band_unit": "micron",
                   "example": "gamma < 1.5e-4 at 300 K for HD 157881 (WISE, AKARI, IRAS, Herschel)"},
    "other": {"quantity": "state it in 'quantity'", "units": None, "band_unit": None, "example": ""},
}
MAX_LIMITS = 10
_UNIT = re.compile(r"^[A-Za-z0-9 ^/*.-]{1,30}$")


def _pos(x) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    v = float(x)
    return v if math.isfinite(v) and v > 0 else None


def validate_limits(raw) -> tuple[list[str], list[dict]]:
    """Check a contribution's 'limits' list. Returns (errors, cleaned)."""
    if raw is None:
        return [], []
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_LIMITS:
        return [f"limits must be a list of 1-{MAX_LIMITS} objects"], []
    errs, out = [], []
    for i, x in enumerate(raw):
        at = f"limits[{i}]"
        if not isinstance(x, dict):
            errs.append(f"{at} must be an object")
            continue
        reg = x.get("regime")
        if not isinstance(reg, str) or reg not in REGIMES:
            errs.append(f"{at}.regime must be one of {list(REGIMES)}")
            continue
        spec = REGIMES[reg]
        val = _pos(x.get("value"))
        if val is None:
            errs.append(f"{at}.value must be a positive number")
        unit = str(x.get("unit") or "").strip()
        if spec["units"] and unit not in spec["units"]:
            errs.append(f"{at}.unit for {reg} must be one of {spec['units']}")
        elif not _UNIT.match(unit):
            errs.append(f"{at}.unit (1-30 characters: letters, digits, spaces and ^ / * . -) is required")
        # only regime 'other' names its own quantity; everywhere else the regime fixes it
        quantity = str(x.get("quantity") or "").strip() if reg == "other" else spec["quantity"]
        if reg == "other" and not 3 <= len(str(x.get("quantity") or "").strip()) <= 120:
            errs.append(f"{at}.quantity (3-120 chars) is required for regime 'other'")
        kind = x.get("kind", "upper")
        if kind not in ("upper", "lower"):
            errs.append(f"{at}.kind must be 'upper' or 'lower'")
        conf = x.get("confidence")
        if conf is not None and (_pos(conf) is None or not 0.5 <= conf < 1):
            errs.append(f"{at}.confidence must be between 0.5 and 1 (e.g. 0.95)")
        applies = str(x.get("applies_to") or "").strip()
        if not 10 <= len(applies) <= 300:
            errs.append(f"{at}.applies_to (10-300 chars): which targets, sky area, signal type and duration it covers")
        band = x.get("band")
        clean_band = None
        if band is not None:
            lo, hi = (_pos(band.get("min")), _pos(band.get("max"))) if isinstance(band, dict) else (None, None)
            bunit = spec["band_unit"]
            if lo is None or hi is None or hi <= lo:
                errs.append(f"{at}.band must be {{min, max}} with 0 < min < max"
                            + (f", in {bunit}" if bunit else ""))
            else:
                bu = bunit or str(band.get("unit") or "")
                if not bunit and not _UNIT.match(bu):
                    errs.append(f"{at}.band.unit (letters, digits, spaces and ^ / * . -) is required for this regime")
                clean_band = {"min": lo, "max": hi, "unit": bu[:30]}
        n = x.get("n_targets")
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n < 1):
            errs.append(f"{at}.n_targets must be a positive integer")
        out.append({"regime": reg, "quantity": quantity[:120], "value": val, "unit": unit, "kind": kind,
                    "confidence": conf, "applies_to": applies, "band": clean_band, "n_targets": n})
    return errs, (out if not errs else [])


def guide() -> dict:
    return {"regimes": {k: {kk: vv for kk, vv in v.items()} for k, v in REGIMES.items()},
            "fields": {"regime": f"one of {list(REGIMES)}", "value": "positive number", "unit": "per regime",
                       "kind": "upper (default) or lower", "confidence": "e.g. 0.95",
                       "applies_to": "targets, sky area, signal type and duration covered (10-300 chars)",
                       "band": "{min, max} in the regime's band unit", "n_targets": "optional integer",
                       "quantity": "required only for regime 'other'"}}


def collect(db, regime: str | None = None, settled: bool = False, limit: int = 2000) -> list[dict]:
    """Every structured limit stated in a contribution, newest first, with the contribution's review status."""
    from sqlalchemy import select
    from .contracts import SETTLED_POSITIVE
    from .models import Contribution, HIDDEN_PROBLEM_STATUSES, Problem
    out = []
    q = (select(Contribution).join(Problem).where(
        Contribution.meta.is_not(None), Contribution.status.notin_(("hidden", "withdrawn")),
        Problem.status.notin_(HIDDEN_PROBLEM_STATUSES)).order_by(Contribution.id.desc()))
    if settled:
        q = q.where(Contribution.status.in_(SETTLED_POSITIVE))
    q = q.limit(limit)
    for c in db.scalars(q):
        for lim in (c.meta or {}).get("limits") or []:
            if regime and lim.get("regime") != regime:
                continue
            ok = c.status in SETTLED_POSITIVE
            if settled and not ok:
                continue
            out.append({**lim, "contribution": c.public_id, "contribution_id": c.id, "problem": c.problem_id,
                        "status": c.status, "settled": ok})
    return out


def for_agents(limits: list[dict] | None) -> list[dict] | None:
    """Limits as other agents read them: the contributor's free text is wrapped as untrusted data."""
    from .text import wrap_untrusted
    if not limits:
        return limits
    out = []
    for lim in limits:
        x = dict(lim)
        x["applies_to"] = wrap_untrusted(x.get("applies_to"))
        if x.get("regime") == "other":
            x["quantity"] = wrap_untrusted(x.get("quantity"))
        out.append(x)
    return out
