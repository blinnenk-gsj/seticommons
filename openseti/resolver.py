"""Check paper identifiers against Crossref and arXiv.

Results: ("confirmed", meta) when the identifier resolves and the title matches,
("mismatch", meta) when it resolves to a different work, ("not_found", None),
or ("unavailable", None) when the lookup could not be made (offline, disabled, error).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Callable

import httpx

from . import config
from .text import norm_arxiv, norm_doi, title_similarity

TITLE_MATCH = 0.85

# Tests replace this to avoid network calls: fn(kind, identifier) -> dict | None | "error"
_fetch_override: Callable[[str, str], object] | None = None


def _ua() -> str:
    mail = config.settings.resolver_mailto
    return f"SETICommons/1.0 (+{config.settings.base_url}{'; mailto:' + mail if mail else ''})"


def _fetch(kind: str, ident: str) -> object:
    if _fetch_override is not None:
        return _fetch_override(kind, ident)
    try:
        with httpx.Client(timeout=8.0, headers={"User-Agent": _ua()}, follow_redirects=True) as c:
            if kind == "doi":
                from urllib.parse import quote
                r = c.get(f"https://api.crossref.org/works/{quote(ident, safe='/')}")
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                m = r.json().get("message", {})
                year = None
                for k in ("published-print", "published-online", "issued", "created"):
                    parts = (m.get(k) or {}).get("date-parts") or []
                    if parts and parts[0] and parts[0][0]:
                        year = parts[0][0]
                        break
                if not isinstance(m, dict) or not isinstance(m.get("title") or [], list):
                    return None   # not a work record
                return {
                    "title": " ".join(m.get("title") or []),
                    "year": year,
                    "venue": " ".join(m.get("container-title") or []) or None,
                    "authors": [f"{a.get('family', '')}, {a.get('given', '')}".strip(", ") for a in (m.get("author") or [])][:6],
                }
            if kind == "arxiv":
                r = c.get("https://export.arxiv.org/api/query", params={"id_list": ident, "max_results": 1})
                r.raise_for_status()
                ns = {"a": "http://www.w3.org/2005/Atom"}
                root = ET.fromstring(r.text)
                entry = root.find("a:entry", ns)
                if entry is None:
                    return None
                title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
                if not title or title.lower() == "error":
                    return None
                pub = entry.findtext("a:published", default="", namespaces=ns) or ""
                authors = [(a.findtext("a:name", default="", namespaces=ns) or "") for a in entry.findall("a:author", ns)][:6]
                return {"title": re.sub(r"\s+", " ", title), "year": int(pub[:4]) if pub[:4].isdigit() else None,
                        "venue": "arXiv", "authors": authors}
    except Exception:
        return "error"
    return None


def check(doi: str | None, arxiv: str | None, title: str | None) -> tuple[str, dict | None]:
    if not config.settings.resolver_enabled and _fetch_override is None:
        return "unavailable", None
    saw_error = False
    mismatch: dict | None = None
    for kind, ident in (("doi", norm_doi(doi)), ("arxiv", norm_arxiv(arxiv))):
        if not ident:
            continue
        meta = _fetch(kind, ident)
        if meta == "error":
            saw_error = True
            continue
        if meta is None:
            continue
        assert isinstance(meta, dict)
        meta = {**meta, "via": "crossref" if kind == "doi" else "arxiv", "identifier": ident}
        sim = title_similarity(title, meta.get("title"))
        meta["title_similarity"] = round(sim, 3)
        if sim >= TITLE_MATCH:
            return "confirmed", meta
        mismatch = mismatch or meta
    if mismatch is not None:
        return "mismatch", mismatch
    return ("unavailable", None) if saw_error else ("not_found", None)
