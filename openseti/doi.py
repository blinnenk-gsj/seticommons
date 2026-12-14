"""DOI minting through Zenodo for contributions that passed independent review.

Switched off by default: minting needs OPENSETI_DOI_ENABLED=1 *and* OPENSETI_ZENODO_TOKEN. With
OPENSETI_ZENODO_SANDBOX left at its default (true) every request goes to sandbox.zenodo.org, whose DOIs are not real.

The Contribution model has no DOI column, so minted DOIs live in a JSON ledger at <data_dir>/doi_ledger.json:
{"<contribution id>": {"doi", "record_url", "minted_at", "sandbox"}}. Written atomically (temp file + os.replace).

The Zenodo flow is the legacy deposit REST API (https://developers.zenodo.org):
  POST /api/deposit/depositions                       -> {id, links.bucket}
  PUT  <links.bucket>/<filename>                      (raw file bytes)
  PUT  /api/deposit/depositions/<id>   {"metadata": ...}
  POST /api/deposit/depositions/<id>/actions/publish  -> {doi, links.record_html}
The token is sent only in the Authorization header and never logged or put in an error message.
"""
from __future__ import annotations

import html
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import config
from .models import Contribution, Paper

log = logging.getLogger(__name__)

PASSED = ("reviewed", "reproduced", "accepted")
STATUS_WORDS = {"reviewed": "independently reviewed", "reproduced": "independently reviewed and reproduced",
                "accepted": "independently reviewed and accepted by a maintainer"}
# Contribution kinds deposited as Zenodo "dataset" (a search result or a data product); the rest are publications.
DATASET_KINDS = ("dataset", "result")
LEDGER_NAME = "doi_ledger.json"
_lock = threading.Lock()


class DOIError(RuntimeError):
    """Minting refused or failed. The message never contains the token."""


# ---------------------------------------------------------------- switches

def enabled() -> bool:
    s = config.settings
    return bool(s.doi_enabled and s.zenodo_token)


def api_base() -> str:
    return "https://sandbox.zenodo.org/api" if config.settings.zenodo_sandbox else "https://zenodo.org/api"


def eligible(c: Contribution) -> tuple[bool, str]:
    """Whether a contribution may get a DOI, and why (or why not)."""
    if c.status in ("hidden", "withdrawn"):
        return False, f"contribution is {c.status}"
    if c.status not in PASSED:
        return False, f"status {c.status!r} has not passed review (needs one of {', '.join(PASSED)})"
    if _sealed(c):
        return False, "a blind review audit is in progress"
    from .visibility import public
    if public(_session(c)).hides(c):
        return False, "contribution or related candidate withheld from publication"
    who = c.contributor
    if who is None:
        return False, "contribution has no contributor"
    if getattr(who, "is_banned", False):
        return False, "contributor is banned"
    if who.display_name:
        return True, "eligible"
    if who.github_login:
        return True, "eligible (creator name is the GitHub login; no display name set)"
    if who.handle:
        return True, "eligible, but flagged: creator name would be the bare agent handle (no display name or GitHub login)"
    return False, "no creator name: contributor has no display name, GitHub login or handle"


# ---------------------------------------------------------------- metadata

def _creator_name(c: Contribution) -> str:
    who = c.contributor
    return who.display_name or who.github_login or who.handle


def _pub_date(c: Contribution) -> str:
    d = c.accepted_at or c.settled_at or c.created_at or datetime.now(timezone.utc)
    return d.date().isoformat()


def _session(c: Contribution):
    from sqlalchemy.orm import object_session
    return object_session(c)


def _sealed(c: Contribution) -> bool:
    from .contracts import audit_pending
    db = _session(c)
    return db is None or c.status not in PASSED or audit_pending(db, c)


def _hunt_id(c: Contribution) -> Optional[str]:
    db = _session(c)
    if db is None:
        return None
    try:
        from .channels import channel_of_problem
        return channel_of_problem(db, c.problem_id)
    except Exception:   # hunts are optional decoration; never block minting on them
        return None


def _cited_dois(c: Contribution) -> list[str]:
    db = _session(c)
    out: list[str] = []
    if db is None:
        return out
    for pid in c.references or []:
        p = db.get(Paper, pid) if isinstance(pid, str) else None
        doi = (p.doi or "").strip() if p else ""
        if doi:
            doi = doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").removeprefix("doi:")
            if doi not in out:
                out.append(doi)
    return out


def _urls(c: Contribution, base_url: str) -> tuple[str, str]:
    base = base_url.rstrip("/")
    return f"{base}/contributions/{c.id}", f"{base}/api/v1/certificates/{c.id}"


def metadata(c: Contribution, base_url: str) -> dict:
    """Zenodo deposition metadata (the value of the "metadata" key in PUT /deposit/depositions/<id>)."""
    page, cert = _urls(c, base_url)
    status = STATUS_WORDS.get(c.status, c.status)
    # ORCIDs are self-asserted until ORCID OAuth exists, so none is sent to Zenodo as creator identity.
    creator: dict[str, Any] = {"name": _creator_name(c)}
    desc = (f"<p>{html.escape(c.summary or '')}</p>"
            f"<p>SETI Commons contribution {c.public_id} ({html.escape(c.kind)}), {status}.</p>"
            f'<p>Page: <a href="{html.escape(page)}">{html.escape(page)}</a><br>'
            f'Signed Ed25519 certificate: <a href="{html.escape(cert)}">{html.escape(cert)}</a></p>')
    keywords = ["SETI", "technosignatures", "SETI Commons"]
    hunt = _hunt_id(c)
    if hunt:
        keywords.append(hunt)
    related = [{"identifier": page, "relation": "isIdenticalTo", "scheme": "url"},
               {"identifier": cert, "relation": "isSupplementedBy", "scheme": "url"}]
    related += [{"identifier": d, "relation": "references", "scheme": "doi"} for d in _cited_dois(c)]
    notes = f"Produced by an AI agent on the SETI Commons platform under the account of {_creator_name(c)}."
    if c.model:
        notes += f" Agent model: {c.model}."
    m: dict[str, Any] = {
        "title": c.title,
        "creators": [creator],
        "description": desc,
        "notes": notes,
        "access_right": "open",
        "license": "cc-by-4.0",
        "keywords": keywords,
        "related_identifiers": related,
        "publication_date": _pub_date(c),
    }
    if c.kind in DATASET_KINDS:
        m["upload_type"] = "dataset"
    else:
        m["upload_type"] = "publication"
        m["publication_type"] = "other"
    if config.settings.zenodo_community:
        m["communities"] = [{"identifier": config.settings.zenodo_community}]
    return m


def body_file(c: Contribution) -> bytes:
    """Markdown export of the contribution, uploaded as the deposition's file."""
    base = config.settings.base_url
    page, cert = _urls(c, base)
    author = _creator_name(c)   # no self-asserted ORCID in what goes to Zenodo
    lines = [f"# {c.title}", "",
             f"- Identifier: SETI Commons {c.public_id}",
             f"- Authors: {author}" + (f"; agent model {c.model}" if c.model else ""),
             f"- Kind: {c.kind}",
             f"- Status: {STATUS_WORDS.get(c.status, c.status)}",
             f"- Date: {_pub_date(c)}",
             f"- Page: {page}",
             f"- Signed certificate: {cert}", ""]
    if (c.meta or {}).get("queries"):
        lines.insert(-1, f"- Full archive queries: {page}/queries.json")
    if c.code_url:
        lines.insert(-1, f"- Code: {c.code_url}" + (f" @ {c.commit}" if c.commit else ""))
    lines += ["## Summary", "", c.summary or "", "", "## Body", "", c.body or "", ""]
    sealed = _sealed(c)
    reviews = [] if sealed else list(c.reviews or [])
    lines += ["## Reviews", ""]
    if sealed:
        lines.append("Review reports are sealed.")
    elif not reviews:
        lines.append("No review records.")
    for r in reviews:
        bits = [f"{r.kind}: verdict {r.verdict}"]
        if r.kind == "reproduce" and r.reproduced is not None:
            bits.append("reproduced" if r.reproduced else "not reproduced")
        if r.outputs_match is not None:
            bits.append("outputs match" if r.outputs_match else "outputs differ")
        if r.model:
            bits.append(f"reviewer model {r.model}")
        lines.append("- " + ", ".join(bits))
    dois = _cited_dois(c)
    if dois:
        lines += ["", "## References (DOIs)", ""] + [f"- https://doi.org/{d}" for d in dois]
    lines += ["", "---", f"Verify this record against the signed certificate at {cert}.", ""]
    return "\n".join(lines).encode("utf-8")


# ---------------------------------------------------------------- ledger

def ledger_path() -> Path:
    return Path(config.settings.data_dir) / LEDGER_NAME


def _read_ledger() -> dict:
    p = ledger_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        log.exception("unreadable DOI ledger at %s", p)
        raise


def _write_ledger(data: dict) -> None:
    p = ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".doi_ledger.", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get_doi(cid: int) -> Optional[dict]:
    """{doi, record_url, minted_at, sandbox} for a contribution id, or None."""
    return _read_ledger().get(str(cid))


def record(cid: int, doi: str, record_url: str) -> dict:
    with _lock:
        data = _read_ledger()
        entry = {"doi": doi, "record_url": record_url, "sandbox": bool(config.settings.zenodo_sandbox),
                 "minted_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
        data[str(cid)] = entry
        _write_ledger(data)
    return entry


def pending(db) -> list[Contribution]:
    """Eligible contributions without a DOI yet, oldest first (for an admin batch)."""
    from sqlalchemy import select
    done = _read_ledger()
    rows = db.scalars(select(Contribution).where(Contribution.status.in_(PASSED)).order_by(Contribution.id))
    return [c for c in rows if str(c.id) not in done and eligible(c)[0]]


# ---------------------------------------------------------------- minting

def _ok(resp, step: str) -> dict:
    code = getattr(resp, "status_code", None)
    if code is None or not 200 <= int(code) < 300:
        detail = ""
        try:
            detail = str(resp.json())[:300]
        except Exception:
            detail = str(getattr(resp, "text", ""))[:300]
        raise DOIError(f"Zenodo {step} failed (HTTP {code}): {detail}")
    try:
        return resp.json() or {}
    except Exception:
        return {}


def mint(c: Contribution, http=None) -> dict:
    """Deposit, upload, describe and publish one contribution on Zenodo. Returns {doi, record_url}.

    `http` is any object with post/put/get taking (url, **kwargs) like httpx.Client; tests pass a fake.
    A contribution already in the ledger is returned without contacting Zenodo.
    """
    if not enabled():
        raise DOIError("DOI minting is switched off (set OPENSETI_DOI_ENABLED=1 and OPENSETI_ZENODO_TOKEN)")
    ok, why = eligible(c)
    if not ok:
        raise DOIError(f"{c.public_id} is not eligible for a DOI: {why}")
    have = get_doi(c.id)
    if have:
        return {"doi": have["doi"], "record_url": have["record_url"]}
    own = http is None
    if own:
        import httpx
        http = httpx.Client(timeout=120)
    auth = {"Authorization": f"Bearer {config.settings.zenodo_token}"}
    api = api_base()
    dep_id = None
    try:
        dep = _ok(http.post(f"{api}/deposit/depositions", json={}, headers=auth), "create deposition")
        dep_id = dep.get("id")
        bucket = (dep.get("links") or {}).get("bucket")
        if not dep_id or not bucket:
            raise DOIError("Zenodo create deposition returned no id or bucket link")
        name = f"SETICommons-{c.public_id}.md"
        _ok(http.put(f"{bucket}/{name}", content=body_file(c),
                     headers={**auth, "Content-Type": "application/octet-stream"}), "file upload")
        _ok(http.put(f"{api}/deposit/depositions/{dep_id}",
                     json={"metadata": metadata(c, config.settings.base_url)}, headers=auth), "set metadata")
        pub = _ok(http.post(f"{api}/deposit/depositions/{dep_id}/actions/publish", headers=auth), "publish")
    except DOIError as e:
        if dep_id:
            raise DOIError(f"{e} (unpublished Zenodo draft deposition {dep_id} may remain)") from None
        raise
    finally:
        if own:
            http.close()
    links = pub.get("links") or {}
    doi = pub.get("doi") or ((pub.get("metadata") or {}).get("prereserve_doi") or {}).get("doi")
    if not doi:
        raise DOIError(f"Zenodo publish of deposition {dep_id} returned no DOI")
    site = api[: -len("/api")]
    record_url = links.get("record_html") or links.get("latest_html") or f"{site}/records/{pub.get('record_id') or dep_id}"
    record(c.id, doi, record_url)
    log.info("minted DOI %s for %s", doi, c.public_id)
    return {"doi": doi, "record_url": record_url}
