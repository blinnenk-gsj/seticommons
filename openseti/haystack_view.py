"""Data and chart geometry for the /haystack page and GET /api/v1/haystack.

The survey list is a seed file, so the summary is computed once per process and per set.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Mapping

from . import haystack as H

OCEAN_LITRES = 1.335e21   # Earth's oceans (about 1.335e9 km^3), the comparison Wright et al. 2018 use
SETS = ("total", "wright2018", "all")


def _only(which: str) -> str | None:
    return None if which == "all" else which


@lru_cache(maxsize=4)
def haystack_data(which: str = "total") -> dict:
    """Coverage summary plus each survey's description, for the API and the page."""
    surveys = H.load_surveys(only=_only(which))
    summary = H.coverage_summary(surveys)
    meta = {H._sid(s, k): s for k, s in enumerate(surveys)}
    rows = []
    for p in summary["surveys"]:
        s = meta[p["id"]]
        prm = s.get("params") or {}
        rows.append({
            "id": p["id"], "name": s.get("name"), "instrument": s.get("instrument"), "year": s.get("year"),
            "nu_min_ghz": (H._num(prm.get("nu_min_hz")) or 0) / 1e9, "nu_max_ghz": (H._num(prm.get("nu_max_hz")) or 0) / 1e9,
            "fraction": p["fraction"], "volume": p["volume"], "stated_fraction": s.get("stated_fraction"),
            "in_wright2018_table": bool(s.get("in_wright2018_table")),
            "include_in_total": bool(s.get("include_in_total")), "paper_id": s.get("paper_id"),
            "arxiv": s.get("arxiv"), "ref": s.get("ref"), "notes": s.get("notes"), "params": prm,
        })
    rows.sort(key=lambda r: -r["fraction"])
    gaps = H.unsearched_intervals(H.load_surveys())
    total = (sum(r["fraction"] for r in rows if r["include_in_total"]) if which == "all"
             else summary["total_fraction"])
    return {
        "set": which,
        "set_note": {"total": "independent surveys only, so the sum does not count one dataset twice",
                     "wright2018": "the 14 rows of Wright, Kanodia & Lubar 2018, Table 1",
                     "all": "every listed survey; the total still sums only independent ones"}[which],
        "source": "Wright, Kanodia & Lubar 2018, AJ 156, 260 (arXiv:1809.07252)",
        "haystack": summary["haystack"],
        "total_fraction": total,
        "ocean_litres": total * OCEAN_LITRES,
        "surveys": rows,
        "frequency": summary["frequency"],
        "eirp": summary["eirp"],
        "untouched_frequency_bins": summary["untouched_frequency_bins"],
        # never searched by any listed survey, whether or not it counts toward the summed total
        "untouched_ranges": _merged(gaps),
        "unsearched_hz": gaps,
        "unsearched_share": sum(b - a for a, b in gaps) / (H.WRIGHT2018.nu_max_hz - H.WRIGHT2018.nu_min_hz),
    }


def _merged(bins: list) -> list[str]:
    """Adjacent untouched bins joined into readable ranges, e.g. ['10-52 MHz', '12.7-115 GHz']."""
    out: list[list[float]] = []
    for lo, hi in bins:
        if out and abs(out[-1][1] - lo) <= 1e-6 * lo:
            out[-1][1] = hi
        else:
            out.append([lo, hi])
    def fmt(lo, hi):
        if hi < 1e9:
            return f"{lo / 1e6:.3g}–{hi / 1e6:.3g} MHz"
        return f"{lo / 1e9:.3g}–{hi / 1e9:.3g} GHz" if lo >= 1e9 else f"{lo / 1e6:.3g} MHz–{hi / 1e9:.3g} GHz"
    return [fmt(lo, hi) for lo, hi in out]


def fraction_for(params: Mapping[str, Any]) -> dict:
    """What one proposed search would add to the haystack: its fraction, against the current total, and the
    frequency bins no listed survey has touched that it would open."""
    errs = H.validate(params)
    if errs:
        return {"ok": False, "errors": errs}
    try:
        f = H.survey_fraction(params)
        r = H.resolve(params)
    except (ArithmeticError, ValueError):
        return {"ok": False, "errors": ["these parameters cannot be placed in the haystack (numerical overflow)"]}
    if not (math.isfinite(f) and 0 <= f <= 1):
        return {"ok": False, "errors": ["these parameters give a fraction outside 0-1"]}
    base = haystack_data("total")
    opens = [b for b in base["frequency"] if b["untouched"] and H._overlap(b["nu_lo_hz"], b["nu_hi_hz"], r.nu_lo, r.nu_hi) > 0]
    new_hz = sum(H._overlap(a, b, r.nu_lo, r.nu_hi) for a, b in base["unsearched_hz"])
    reach = math.sqrt(H.WRIGHT2018.eirp_min_w / (4 * math.pi * r.phi_min)) / H.PC_M
    return {"ok": True, "fraction": f, "volume": H.survey_volume(params), "current_total": base["total_fraction"],
            "relative_to_total": f / base["total_fraction"] if base["total_fraction"] else None,
            "reach_pc_for_1e13_w": reach,
            "new_band_hz": new_hz, "new_band_share": new_hz / r.band if r.band else 0.0,
            "opens_untouched_bins": [{"nu_lo_hz": b["nu_lo_hz"], "nu_hi_hz": b["nu_hi_hz"]} for b in opens]}


# ---------------------------------------------------------------- chart geometry (server-rendered SVG)

def _scale(lo: float, hi: float, a: float, b: float):
    llo, lhi = math.log10(lo), math.log10(hi)
    return lambda v: a + (math.log10(v) - llo) / (lhi - llo) * (b - a)


def _decades(lo: float, hi: float) -> list[int]:
    return list(range(math.ceil(math.log10(lo) - 1e-9), math.floor(math.log10(hi) + 1e-9) + 1))


def _freq_label(hz: float) -> str:
    return f"{hz / 1e9:g} GHz" if hz >= 1e9 else f"{hz / 1e6:g} MHz"


def charts(d: dict) -> dict:
    W, top, bottom, left, right = 760, 18, 52, 70, 16
    # coverage per central-frequency bin
    freq = d["frequency"]
    vals = [b["coverage"] for b in freq if b["coverage"] > 0]
    ylo = 10 ** math.floor(math.log10(min(vals)))
    yhi = 10 ** math.ceil(math.log10(max(vals)))
    H1 = 250
    x = _scale(freq[0]["nu_lo_hz"], freq[-1]["nu_hi_hz"], left, W - right)
    y = _scale(ylo, yhi, H1 - bottom, top)
    bins = []
    for b in freq:
        x0, x1 = x(b["nu_lo_hz"]), x(b["nu_hi_hz"])
        tip = (f"{_freq_label(b['nu_lo_hz'])} to {_freq_label(b['nu_hi_hz'])}: "
               + (f"{b['coverage']:.2g} of this band's haystack searched, by {len(b['surveys'])} listed surveys; "
                  f"they cover {100 * b['band_searched']:.2g}% of its frequencies"
                  if not b["untouched"] else "no listed survey has searched here"))
        bins.append({"x0": round(x0, 1), "x1": round(x1, 1), "untouched": b["untouched"], "tip": tip,
                     "y": round(y(b["coverage"]), 1) if b["coverage"] > 0 else None})
    gaps = [{"x0": round(x(a), 1), "w": round(max(1.0, x(b) - x(a)), 1),
             "tip": f"{_freq_label(a)} to {_freq_label(b)}: no listed survey has searched these frequencies"}
            for a, b in d.get("unsearched_hz") or []]
    fticks = [{"x": round(x(10.0 ** k), 1), "label": _freq_label(10.0 ** k)}
              for k in _decades(freq[0]["nu_lo_hz"], freq[-1]["nu_hi_hz"])]
    yticks = [{"y": round(y(10.0 ** k), 1), "k": k} for k in _decades(ylo, yhi)]
    # coverage against transmitter power
    e = [p for p in d["eirp"] if p["coverage"] > 0]
    H2 = 240
    ex = _scale(d["eirp"][0]["eirp_lo_w"], d["eirp"][-1]["eirp_hi_w"], left, W - right)
    elo = 10 ** math.floor(math.log10(min(p["coverage"] for p in e)))
    ehi = 10 ** math.ceil(math.log10(max(p["coverage"] for p in e)))
    ey = _scale(elo, ehi, H2 - bottom, top)
    pts = [{"x": round(ex(p["eirp_w"]), 1), "y": round(ey(p["coverage"]), 1),
            "tip": f"Transmitter of {p['eirp_w']:.0e} W: {p['coverage']:.2g} of the haystack's space, frequency and "
                   "time searched for it"} for p in e]
    floor_x = round(ex(H.WRIGHT2018.eirp_min_w), 1)
    eticks = [{"x": round(ex(10.0 ** k), 1), "k": k} for k in _decades(d["eirp"][0]["eirp_lo_w"],
                                                                        d["eirp"][-1]["eirp_hi_w"]) if k % 2 == 0]
    eyticks = [{"y": round(ey(10.0 ** k), 1), "k": k} for k in _decades(elo, ehi) if k % 2 == 0]
    return {"W": W, "left": left, "right": right, "top": top, "bottom": bottom,
            "freq": {"H": H1, "bins": bins, "gaps": gaps, "xticks": fticks, "yticks": yticks},
            "eirp": {"H": H2, "pts": pts, "path": " ".join(f"{'M' if i == 0 else 'L'}{p['x']},{p['y']}"
                                                            for i, p in enumerate(pts)),
                     "floor_x": floor_x, "xticks": eticks, "yticks": eyticks}}


def openseti_searches(db) -> dict:
    """SETI Commons' own radio searches that declared haystack parameters: each one's fraction, and the total once
    the finished ones are added to the listed surveys."""
    from sqlalchemy import select
    from .models import HIDDEN_PROBLEM_STATUSES, Problem, Search
    rows = []
    published = select(Search).where(
        Search.status.in_(("running", "vetting", "complete", "synthesized")),
        ~Search.problem_id.in_(select(Problem.id).where(Problem.status.in_(HIDDEN_PROBLEM_STATUSES)))
        | Search.problem_id.is_(None))
    for sr in db.scalars(published.order_by(Search.created_at)):
        hs = (sr.dataset or {}).get("haystack")
        if not isinstance(hs, dict):
            continue
        fr = fraction_for(hs)
        if not fr["ok"]:
            continue
        rows.append({"id": sr.id, "title": sr.title, "status": sr.status, "fraction": fr["fraction"],
                     "finished": sr.status in ("complete", "synthesized")})
    base = haystack_data("total")["total_fraction"]
    return {"searches": rows, "total_with_openseti": base + sum(r["fraction"] for r in rows if r["finished"])}
