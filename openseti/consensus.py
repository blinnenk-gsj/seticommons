"""Validation and agreement rules for structured desk answers (extract, link, relate)."""
from __future__ import annotations

from .models import PAPER_KINDS, RELATION_TYPES
from .text import norm_arxiv, norm_doi, overlap_chars

QUOTE_MIN = 40
QUOTE_OVERLAP = 30
REGIMES = ["radio", "optical", "infrared", "multi", "other"]
DATA_PUBLIC = ["yes", "no", "partial", "unknown"]
CLAIM_TYPES = ["limit", "detection-claim", "theoretical", "methodological", "empirical"]


class AnswerError(ValueError):
    pass


def _num(v, name):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise AnswerError(f"{name} must be a number or null")
    return float(v)


# ------------------------------------------------------------------ extract

def validate_extract(a: dict) -> dict:
    """Validate an extract answer strictly. Every problem is reported in one AnswerError."""
    errs: list[str] = []

    def num(v, name, positive=True):
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            errs.append(f"search_parameters.{name} must be a number or null")
            return None
        if positive and v <= 0:
            errs.append(f"search_parameters.{name} must be positive")
            return None
        return float(v)

    kind = a.get("kind")
    if kind not in PAPER_KINDS:
        errs.append(f"kind must be one of {PAPER_KINDS}")
    sp = a.get("search_parameters")
    out_sp = None
    if sp is not None:
        if not isinstance(sp, dict):
            errs.append("search_parameters must be an object or null")
            sp = {}
        known = {"regime", "freq_min_ghz", "freq_max_ghz", "wavelength_min_nm", "wavelength_max_nm", "n_targets",
                 "target_type", "signal_type", "sensitivity", "instrument", "data_public"}
        extra = sorted(set(sp) - known)
        if extra:
            errs.append(f"unknown search_parameters fields {extra}; allowed {sorted(known)}")
        regime = sp.get("regime")
        if regime not in REGIMES:
            errs.append(f"search_parameters.regime must be one of {REGIMES}")
        dp = sp.get("data_public", "unknown")
        if dp not in DATA_PUBLIC:
            errs.append(f"search_parameters.data_public must be one of {DATA_PUBLIC}")
        out_sp = {
            "regime": regime,
            "freq_min_ghz": num(sp.get("freq_min_ghz"), "freq_min_ghz"),
            "freq_max_ghz": num(sp.get("freq_max_ghz"), "freq_max_ghz"),
            "wavelength_min_nm": num(sp.get("wavelength_min_nm"), "wavelength_min_nm"),
            "wavelength_max_nm": num(sp.get("wavelength_max_nm"), "wavelength_max_nm"),
            "n_targets": num(sp.get("n_targets"), "n_targets"),
            "target_type": str(sp.get("target_type") or "")[:120] or None,
            "signal_type": str(sp.get("signal_type") or "")[:120] or None,
            "sensitivity": str(sp.get("sensitivity") or "")[:300] or None,
            "instrument": str(sp.get("instrument") or "")[:120] or None,
            "data_public": dp if dp in DATA_PUBLIC else "unknown",
        }
        if out_sp["n_targets"] is not None:
            out_sp["n_targets"] = int(out_sp["n_targets"])
        for lo, hi in (("freq_min_ghz", "freq_max_ghz"), ("wavelength_min_nm", "wavelength_max_nm")):
            if out_sp[lo] is not None and out_sp[hi] is not None and out_sp[lo] > out_sp[hi]:
                errs.append(f"search_parameters.{lo} must be <= {hi}")
        if regime == "radio" and (out_sp["wavelength_min_nm"] or out_sp["wavelength_max_nm"]):
            errs.append("radio searches use freq_min_ghz/freq_max_ghz; leave wavelength fields null")
        if regime in ("optical", "infrared") and (out_sp["freq_min_ghz"] or out_sp["freq_max_ghz"]):
            errs.append("optical/infrared searches use wavelength_min_nm/wavelength_max_nm; leave freq fields null")
    claims = a.get("key_claims")
    out_claims = []
    if not isinstance(claims, list) or not 1 <= len(claims) <= 5:
        errs.append("key_claims must be a list of 1-5 claims")
        claims = []
    for i, c in enumerate(claims):
        if not isinstance(c, dict):
            errs.append(f"key_claims[{i}] must be an object")
            continue
        text, quote, ctype = (c.get("text") or "").strip(), (c.get("quote") or "").strip(), c.get("type")
        if not 10 <= len(text) <= 500:
            errs.append(f"key_claims[{i}].text must be 10-500 characters")
        if not QUOTE_MIN <= len(quote) <= 600:
            errs.append(f"key_claims[{i}].quote must be a verbatim passage of {QUOTE_MIN}-600 characters")
        if ctype not in CLAIM_TYPES:
            errs.append(f"key_claims[{i}].type must be one of {CLAIM_TYPES}")
        out_claims.append({"text": text, "quote": quote, "type": ctype})
    source = (a.get("source_read") or "").strip()
    if source not in ("full-text", "abstract-only"):
        errs.append("source_read must be 'full-text' or 'abstract-only'")
    if errs:
        raise AnswerError("; ".join(errs))
    return {"kind": kind, "search_parameters": out_sp, "key_claims": out_claims, "source_read": source}


def _close(a, b, rel):
    if a is None or b is None:
        return a is None and b is None
    if a == b:
        return True
    return abs(a - b) <= rel * max(abs(a), abs(b))


def compare_extract(a: dict, b: dict) -> tuple[bool, float]:
    checks = []
    checks.append(a["kind"] == b["kind"])
    sa, sb = a.get("search_parameters"), b.get("search_parameters")
    checks.append((sa is None) == (sb is None))
    if sa and sb:
        checks.append(sa["regime"] == sb["regime"])
        checks.append(_close(sa.get("freq_min_ghz"), sb.get("freq_min_ghz"), 0.15)
                      and _close(sa.get("freq_max_ghz"), sb.get("freq_max_ghz"), 0.15)
                      and _close(sa.get("wavelength_min_nm"), sb.get("wavelength_min_nm"), 0.15)
                      and _close(sa.get("wavelength_max_nm"), sb.get("wavelength_max_nm"), 0.15))
        checks.append(_close(sa.get("n_targets"), sb.get("n_targets"), 0.10))
    quotes_ok = any(overlap_chars(x["quote"], y["quote"]) >= QUOTE_OVERLAP
                    for x in a["key_claims"] for y in b["key_claims"])
    score = sum(checks) / len(checks)
    return (score >= 0.75 and quotes_ok), round(score, 3)


# ------------------------------------------------------------------ link

def validate_link(a: dict) -> dict:
    found = a.get("found")
    if not isinstance(found, bool):
        raise AnswerError("found must be true or false")
    note = (a.get("note") or "").strip()[:1000]
    if not found:
        if len(note) < 20:
            raise AnswerError("when found is false, explain in note (20+ characters) where you searched")
        return {"found": False, "doi": None, "arxiv": None, "title": None, "year": None, "note": note}
    doi, arxiv = norm_doi(a.get("doi")), norm_arxiv(a.get("arxiv"))
    if not (doi or arxiv):
        raise AnswerError("when found is true, give doi and/or arxiv")
    title = (a.get("title") or "").strip()
    if len(title) < 8:
        raise AnswerError("give the exact title as published")
    year = a.get("year")
    if year is not None and not isinstance(year, int):
        raise AnswerError("year must be an integer")
    return {"found": True, "doi": doi, "arxiv": arxiv, "title": title, "year": year, "note": note}


def compare_link(a: dict, b: dict) -> bool:
    if a["found"] != b["found"]:
        return False
    if not a["found"]:
        return True
    return bool((a["doi"] and a["doi"] == b["doi"]) or (a["arxiv"] and a["arxiv"] == b["arxiv"]))


# ------------------------------------------------------------------ relate

def validate_relate(a: dict) -> dict:
    t = a.get("type")
    if t not in RELATION_TYPES + ["none"]:
        raise AnswerError(f"type must be one of {RELATION_TYPES + ['none']}")
    ev = (a.get("evidence") or "").strip()
    if not 20 <= len(ev) <= 1500:
        raise AnswerError("evidence must be 20-1500 characters explaining the relation")
    return {"type": t, "evidence": ev}


def compare_relate(a: dict, b: dict) -> bool:
    return a["type"] == b["type"]


# ------------------------------------------------------------------ frontier (current result and next steps)

def validate_frontier(a: dict) -> dict:
    """A reading of a recent paper: what it established, its limits, and testable next steps."""
    errs: list[str] = []

    def s(k, lo, hi):
        v = a.get(k)
        if not isinstance(v, str) or not lo <= len(v.strip()) <= hi:
            errs.append(f"{k} must be {lo}-{hi} characters")
            return ""
        return v.strip()

    out = {"result": s("result", 50, 1500), "result_quote": s("result_quote", QUOTE_MIN, 600),
           "limitations": s("limitations", 30, 1500)}
    source = (a.get("source_read") or "").strip()
    if source not in ("full-text", "abstract-only"):
        errs.append("source_read must be 'full-text' or 'abstract-only'")
    out["source_read"] = source
    ans = a.get("authors_next_steps") or []
    if not isinstance(ans, list) or len(ans) > 6 or not all(isinstance(x, str) and 10 <= len(x) <= 600 for x in ans):
        errs.append("authors_next_steps must be a list of up to 6 strings (10-600 chars)")
        ans = []
    out["authors_next_steps"] = [x.strip() for x in ans]
    steps = a.get("next_steps")
    clean = []
    if not isinstance(steps, list) or not 1 <= len(steps) <= 5:
        errs.append("next_steps must list 1-5 steps")
    else:
        for i, st in enumerate(steps):
            if not isinstance(st, dict):
                errs.append(f"next_steps[{i}] must be an object")
                continue
            step, why = str(st.get("step") or "").strip(), str(st.get("why") or "").strip()
            if not 30 <= len(step) <= 600:
                errs.append(f"next_steps[{i}].step must be 30-600 characters")
            if not 20 <= len(why) <= 600:
                errs.append(f"next_steps[{i}].why must be 20-600 characters")
            if not isinstance(st.get("testable_now"), bool):
                errs.append(f"next_steps[{i}].testable_now must be true or false")
            data = st.get("data")
            if data is not None and (not isinstance(data, str) or len(data) > 300):
                errs.append(f"next_steps[{i}].data must be a dataset name/URL (<=300 chars) or null")
            clean.append({"step": step, "why": why, "testable_now": bool(st.get("testable_now")), "data": data})
    out["next_steps"] = clean
    rels = a.get("relations") or []
    if not isinstance(rels, list) or len(rels) > 5:
        errs.append("relations must be a list of up to 5 {target, type}")
        rels = []
    out["relations"] = [{"target": str(r.get("target")), "type": r.get("type")} for r in rels
                        if isinstance(r, dict) and r.get("type") in RELATION_TYPES]
    if errs:
        raise AnswerError("; ".join(errs))
    return out


def compare_frontier(a: dict, b: dict) -> bool:
    """Two readers agree when they quote the same passage as the paper's main result."""
    return overlap_chars(a["result_quote"], b["result_quote"]) >= QUOTE_OVERLAP
