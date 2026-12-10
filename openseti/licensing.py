"""What may be redistributed in bulk. Paper details that reached the corpus only through the NASA ADS API (no
OpenAlex, DOI or arXiv record) and citation counts taken from ADS fall under the ADS API terms, which do not allow
redistribution. The site shows them with a link to ADS; bulk exports and the public repository leave them out.
Facts available from open sources (OpenAlex is CC0) and the project's own annotations are always included."""
from __future__ import annotations

ADS_WITHHELD = ("title", "authors", "venue", "cited_by")
NOTE = "details from NASA ADS, not redistributed here; see the ADS link"


def _sources(x) -> list:
    return list((x.get("sources") if isinstance(x, dict) else getattr(x, "sources", None)) or [])


def _get(x, k):
    return x.get(k) if isinstance(x, dict) else getattr(x, k, None)


def ads_only(x) -> bool:
    """True when a paper's bibliographic details came only from ADS: an ADS source and no open identifier."""
    src = _sources(x)
    if not any(str(s).startswith("ads") for s in src):
        return False
    return not (_get(x, "openalex") or _get(x, "doi") or _get(x, "arxiv"))


def redact(d: dict) -> dict:
    """A copy of a paper record that is safe to redistribute in bulk."""
    if not ads_only(d):
        return d
    out = {k: v for k, v in d.items() if k not in ADS_WITHHELD}
    out["withheld"] = NOTE
    return out
