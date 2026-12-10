"""Cross-match hook: grey dips found by this ZTF search against those of the Gaia DR4 grey-dip search.

Both searches draw their stars from gaiadr4.gaia_source with the same RUWE and ipd_frac_multi_peak cuts (this
search: G 12.5-16, a subset of the Gaia search's G 10-16), and both name candidates by Gaia DR4 source_id
("gaia_dr4:<id>"), so a star is matched by its id, or else by position within MATCH_ARCSEC.

A dip pair of the same star is a *possible counterpart*, never a confirmation, when the gap between the two
time windows is at most TIME_TOL_D (the tolerance applies once to the gap, not to each window, so two events
more than TIME_TOL_D apart never match). Each pair reports the gap, and, when the records carry the number of
dips and the baseline of their survey, the chance that an unrelated dip of that star falls that close
(chance_coincidence). Calling a pair the same event needs more than this hook gives: the actual exposure times on
both sides of each dip, the depths in comparable bands with uncertainties, and a chance-coincidence estimate
small enough to matter (AMENDMENTS.md, 2026-12-08).

* ZTF window:  [t_start_mjd, t_end_mjd] (MJD, UTC, geocentric).
* Gaia window: [t_start_tcb, t_start_tcb + span_d] in days since JD 2455197.5 (TCB, barycentric); MJD =
  t_tcb + 55197.0. The TCB-UTC offset (about 69 s) and the light-travel time to the barycentre (at most 8.3 min)
  are well below the pad.

    python crossmatch.py ztf_answer.json gaia_answer.json      # candidates of two shard answers
Records can also be rows of the two canonical CSVs (then ra/dec are needed from the sample files), so the counts
of dips accepted by one survey and rejected by the other can be made from the full outputs.
"""
from __future__ import annotations

import json
import math
import sys

MATCH_ARCSEC = 2.0
TIME_TOL_D = 1.0          # maximum gap between the two windows, days (covers TCB-UTC and light-travel time)
GAIA_TCB_TO_MJD = 2455197.5 - 2400000.5      # 55197.0


def _id(rec: dict) -> str:
    sid = str(rec.get("source_id") or rec.get("id") or "")
    return sid.split(":", 1)[1] if ":" in sid else sid


def _sep_arcsec(a: dict, b: dict) -> float | None:
    if None in (a.get("ra"), a.get("dec"), b.get("ra"), b.get("dec")):
        return None
    ra1, d1, ra2, d2 = (math.radians(float(x)) for x in (a["ra"], a["dec"], b["ra"], b["dec"]))
    h = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((ra2 - ra1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(h)))) * 3600.0


def ztf_window(r: dict) -> tuple[float, float]:
    t0 = float(r["t_start_mjd"])
    t1 = float(r["t_end_mjd"]) if r.get("t_end_mjd") is not None else t0 + float(r.get("span_d") or 0.0)
    return t0, t1


def gaia_window(r: dict) -> tuple[float, float]:
    t0 = float(r["t_start_tcb"]) + GAIA_TCB_TO_MJD
    return t0, t0 + float(r.get("span_d") or 0.0)


def gap_days(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Days between two windows; 0 when they overlap."""
    return max(0.0, b[0] - a[1], a[0] - b[1])


def chance_coincidence(r: dict, width_d: float) -> float | None:
    """Probability that one of this survey's dips of the star falls within width_d days of a given time by chance:
    1 - (1 - width/baseline)^n_dips. None when the record does not give n_dips and baseline_d."""
    try:
        n, base = int(r["n_dips"]), float(r["baseline_d"])
    except (KeyError, TypeError, ValueError):
        return None
    if base <= 0 or n <= 0:
        return None
    return round(1.0 - (1.0 - min(1.0, width_d / base)) ** n, 6)


def match(ztf: list[dict], gaia: list[dict], tol: float = TIME_TOL_D) -> list[dict]:
    """Every (ZTF, Gaia) record pair of the same star, with the gap between their dip windows and whether it is a
    possible counterpart (gap <= tol); sorted by ids."""
    out = []
    for z in ztf:
        for g in gaia:
            same = _id(z) != "" and _id(z) == _id(g)
            sep = _sep_arcsec(z, g)
            if not (same or (sep is not None and sep <= MATCH_ARCSEC)):
                continue
            a, b = ztf_window(z), gaia_window(g)
            gap = gap_days(a, b)
            width = (a[1] - a[0]) + (b[1] - b[0]) + 2 * tol
            cz, cg = chance_coincidence(z, width), chance_coincidence(g, width)
            chance = None if cz is None and cg is None else max(x for x in (cz, cg) if x is not None)
            out.append({"ztf_id": _id(z), "gaia_id": _id(g), "sep_arcsec": sep, "same_source_id": same,
                        "ztf_mjd": list(a), "gaia_mjd": list(b), "gap_d": round(gap, 6),
                        "possible_counterpart": gap <= tol, "chance_coincidence": chance})
    return sorted(out, key=lambda m: (m["ztf_id"], m["gaia_id"]))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__)
        return 2
    z = json.load(open(argv[0], encoding="utf-8"))["candidates"]
    g = json.load(open(argv[1], encoding="utf-8"))["candidates"]
    print(json.dumps(match(z, g), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
