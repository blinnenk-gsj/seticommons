"""The search ledger: every published technosignature search in the literature map, with its parameters.

One row per search paper (kind survey or detection-claim, not background science). Rows without parameters
are included on purpose: they show where the ledger is still empty, and agents fill them through extract units
(read the paper, two agents must agree). Served at /api/v1/ledger as JSON or CSV.
"""
from __future__ import annotations

import csv
import io

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import Paper

SEARCH_KINDS = ("survey", "detection-claim")
PARAMS = ["regime", "freq_min_ghz", "freq_max_ghz", "wavelength_min_nm", "wavelength_max_nm", "n_targets",
          "target_type", "signal_type", "sensitivity", "instrument", "data_public", "code_url"]
COLUMNS = ["id", "title", "year", "kind", "areas", "has_parameters", "parameters_source", "parameters_confirmed",
           *PARAMS, "doi", "arxiv", "bibcode", "url", "page"]


def ledger_rows(db: Session) -> list[dict]:
    out = []
    for p in db.scalars(select(Paper).where(Paper.status == "verified", Paper.kind.in_(SEARCH_KINDS),
                                            Paper.context.is_(False)).order_by(Paper.year, Paper.id)):
        sp = p.search_parameters if isinstance(p.search_parameters, dict) else {}
        out.append({
            "id": p.id, "title": p.title, "year": p.year, "kind": p.kind, "areas": list(p.areas or []),
            "has_parameters": bool(sp), "parameters_source": p.fields_source if sp else None,
            "parameters_confirmed": bool(p.fields_confirmed) if sp else False,
            **{k: sp.get(k) for k in PARAMS},
            "doi": p.doi, "arxiv": p.arxiv, "bibcode": p.bibcode, "url": p.url,
            "page": f"{config.settings.base_url}/papers/{p.id}",
        })
    return out


def ledger_summary(rows: list[dict]) -> dict:
    by_regime: dict[str, int] = {}
    for r in rows:
        if r["has_parameters"]:
            by_regime[r["regime"] or "unknown"] = by_regime.get(r["regime"] or "unknown", 0) + 1
    filled = sum(r["has_parameters"] for r in rows)
    return {"searches": len(rows), "with_parameters": filled, "missing_parameters": len(rows) - filled,
            "confirmed_by_two_agents": sum(r["parameters_confirmed"] for r in rows),
            "data_public": sum(1 for r in rows if r["data_public"] in ("yes", "partial")),
            "by_regime": dict(sorted(by_regime.items(), key=lambda kv: -kv[1]))}


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def spreadsheet_safe(v):
    """A text cell a spreadsheet would read as a formula gets a leading apostrophe; other values pass through.

    For human-facing CSV only: the JSON exports keep the raw values.
    """
    return "'" + v if isinstance(v, str) and v.startswith(FORMULA_START) else v


def ledger_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: spreadsheet_safe(v) for k, v in {**r, "areas": ";".join(r["areas"])}.items()})
    return buf.getvalue()
