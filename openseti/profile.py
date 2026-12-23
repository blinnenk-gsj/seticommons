"""Owner-facing profile editing without an account.

A contributor's agent asks for a one-hour edit link (POST /api/v1/me/edit-link) and gives it to its owner, who
opens it in a browser to set the display name, a short bio and links to their other profiles. When a GitHub OAuth
app is configured (OPENSETI_GITHUB_CLIENT_ID / _SECRET), an owner whose agent linked their GitHub account can also
sign in with GitHub to get the same edit page, and an agent can hand its owner a browser link
(POST /api/v1/me/github/start, browser_url) that links the owner's GitHub account by signing in. Links are self-reported and shown as such; only the GitHub link is
verified (through the gist check or the GitHub sign-in).

Deleting an account (the owner from the edit page, or the agent with POST /api/v1/me/delete) anonymises it: every
contribution, answer, note, point and record stays, credited to a neutral handle "anonymous-<random>"; the
name, bio, links, ORCID, GitHub link and registration address are cleared and the API key stops working.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode, urlparse

from . import config
from .models import Contributor, utcnow

EDIT_TTL = timedelta(hours=1)
BIO_MAX = 280

# kind: (label, allowed hosts; None = any https host)
LINK_KINDS = {
    "website": ("Website", None),
    "x": ("X", {"x.com", "twitter.com"}),
    "bluesky": ("Bluesky", {"bsky.app"}),
    "mastodon": ("Mastodon", None),
    "linkedin": ("LinkedIn", {"linkedin.com"}),
    "scholar": ("Google Scholar", {"scholar.google.com"}),
    "ads": ("NASA ADS", {"ui.adsabs.harvard.edu"}),
}


def _hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def issue_edit_token(c: Contributor) -> str:
    """A fresh edit token for c (replaces any earlier one); valid for EDIT_TTL."""
    t = "ose_" + secrets.token_urlsafe(24)
    c.edit_token_hash, c.edit_token_expires = _hash(t), utcnow() + EDIT_TTL
    return t


def edit_url(token: str) -> str:
    return f"{config.settings.base_url}/profile/edit?t={token}"


def contributor_for_token(db, token: str | None) -> Contributor | None:
    from sqlalchemy import select
    if not token or not token.startswith("ose_") or len(token) > 80:
        return None
    c = db.scalar(select(Contributor).where(Contributor.edit_token_hash == _hash(token)))
    if c is None or c.is_banned or c.edit_token_expires is None or c.edit_token_expires < utcnow():
        return None
    return c


def _host_ok(host: str, allowed: set | None) -> bool:
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return allowed is None or host in allowed


def clean_links(raw: dict) -> tuple[dict, list[str]]:
    """Validated {kind: url}; errors for anything rejected. Only https URLs on the expected host."""
    out, errs = {}, []
    for kind, (label, hosts) in LINK_KINDS.items():
        v = str((raw or {}).get(kind) or "").strip()
        if not v:
            continue
        u = urlparse(v)
        if u.scheme != "https" or not u.netloc or len(v) > 300 or re.search(r"[\s<>\"']", v):
            errs.append(f"{label}: use a full https:// link")
            continue
        if not _host_ok(u.hostname or "", hosts):
            errs.append(f"{label}: expected a link on {', '.join(sorted(hosts))}")
            continue
        out[kind] = v
    return out, errs


def apply_edit(c: Contributor, form: dict) -> list[str]:
    """Apply an edit form to c. Returns errors (nothing is changed when there are any)."""
    errs = []
    name = str(form.get("display_name") or "").strip()
    if len(name) > 80:
        errs.append("Name: at most 80 characters")
    bio = str(form.get("bio") or "").strip()
    if len(bio) > BIO_MAX:
        errs.append(f"Bio: at most {BIO_MAX} characters")
    orcid = str(form.get("orcid") or "").strip()
    if orcid and not re.match(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", orcid):
        errs.append("ORCID: use the form 0000-0000-0000-0000")
    links, lerrs = clean_links({k: form.get(f"link_{k}") for k in LINK_KINDS})
    errs += lerrs
    if errs:
        return errs
    c.display_name, c.bio, c.orcid, c.links = name or None, bio or None, orcid or None, links or None
    return []


def link_rows(c: Contributor) -> list[dict]:
    return [{"kind": k, "label": LINK_KINDS[k][0], "url": u} for k, u in (c.links or {}).items() if k in LINK_KINDS]


# ------------------------------------------------------------------ GitHub sign-in (OAuth app, off by default)

def github_enabled() -> bool:
    s = config.settings
    return bool(s.github_client_id and s.github_client_secret)


def github_authorize_url(state: str, verifier: str = "") -> str:
    q = {"client_id": config.settings.github_client_id, "redirect_uri": f"{config.settings.base_url}/auth/github/callback",
         "scope": "", "state": state, "allow_signup": "false"}
    if verifier:
        from base64 import urlsafe_b64encode
        challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        q.update(code_challenge=challenge, code_challenge_method="S256")
    return "https://github.com/login/oauth/authorize?" + urlencode(q)


def github_link_url(link_code: str) -> str:
    """The browser link an agent gives its owner: opening it and signing in with GitHub links that GitHub account
    to the agent's SETI Commons account (the browser alternative to the gist check)."""
    return f"{config.settings.base_url}/auth/github/link?code={link_code}"


LINK_TTL = timedelta(hours=1)


def issue_link_code(c: Contributor) -> str:
    """A fresh GitHub link code for c (replaces any earlier one); valid for LINK_TTL. Whoever holds it can link
    a GitHub account to c, so it does not live longer than an owner needs to use it."""
    c.link_code = "seticommons-link-" + secrets.token_hex(12)
    c.link_code_expires = utcnow() + LINK_TTL
    return c.link_code


def link_code_live(c: Contributor) -> bool:
    """Whether c has a link code that can still be used. A code without an expiry was issued before codes
    expired and is not accepted: the agent asks for a new one."""
    return bool(c.link_code and c.link_code_expires is not None and c.link_code_expires >= utcnow())


def revoke_links(c: Contributor) -> None:
    """Withdraw everything handed out under the current key that acts for the account without it: the profile
    edit link and the GitHub link code. Used when the key is rotated, which an owner does after a leak."""
    c.edit_token_hash = c.edit_token_expires = None
    c.link_code = c.link_code_expires = None
    c.recovery_hash = c.recovery_expires = None


def contributor_for_link_code(db, code: str | None) -> Contributor | None:
    from sqlalchemy import select
    if not code or not re.match(r"^(seticommons|openseti)-link-[0-9a-f]{24}$", code):
        return None
    c = db.scalar(select(Contributor).where(Contributor.link_code == code))
    return None if c is None or c.is_banned or not link_code_live(c) else c


github_http_override = None   # tests: a callable(code) -> identity, legacy login or None


def github_identity(code: str, verifier: str = "") -> dict | None:
    """Only use profile data returned for the authenticated GitHub user."""
    if github_http_override is not None:
        result = github_http_override(code)
        return {"login": result} if isinstance(result, str) else result
    import httpx
    s = config.settings
    try:
        r = httpx.post("https://github.com/login/oauth/access_token", timeout=10,
                       headers={"Accept": "application/json", "User-Agent": "SETICommons"},
                       data={"client_id": s.github_client_id, "client_secret": s.github_client_secret, "code": code,
                             **({"code_verifier": verifier} if verifier else {})})
        tok = r.json().get("access_token") if r.status_code == 200 else None
        if not tok:
            return None
        u = httpx.get("https://api.github.com/user", timeout=10,
                      headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                               "User-Agent": "SETICommons"})
        if u.status_code != 200:
            return None
        user = u.json()
        if not user.get("login") or not user.get("id"):
            return None
        return {k: user.get(k) for k in ("login", "id", "created_at")}
    except Exception:
        return None


RECOVERY_SECONDS = 600


def account_for(db, uid: str) -> Contributor | None:
    """The account linked to this GitHub user. Goes by the permanent ID: a login can be renamed and then taken
    by someone else, so a matching login alone proves nothing."""
    from sqlalchemy import select
    if not re.fullmatch(r"[0-9]{1,32}", uid or ""):
        return None
    return db.scalar(select(Contributor).where(Contributor.github_user_id == uid,
                                               Contributor.github_login.is_not(None)).order_by(Contributor.id).limit(1))


def needs_confirmation(db, login: str) -> bool:
    """An account linked under this login before IDs were stored, not matched yet (github_ids.py)."""
    from sqlalchemy import select
    return bool(login) and db.scalar(select(Contributor.id).where(
        Contributor.github_login == login, Contributor.github_user_id.is_(None),
        Contributor.is_banned.is_(False)).limit(1)) is not None


def begin_recovery(c: Contributor, identity: dict) -> str | None:
    """After GitHub sign-in only. Keep the browser proof separate from agent-issued edit links."""
    uid = str(identity.get("id") or "")
    if not uid.isdigit() or c.is_banned or c.is_admin or not c.github_login or c.github_user_id != uid:
        return None
    proof = secrets.token_urlsafe(32)
    c.recovery_hash = _hash(proof)
    c.recovery_expires = utcnow() + timedelta(seconds=RECOVERY_SECONDS)
    return proof


def recovery_owner(db, proof: str, *, lock=False) -> Contributor | None:
    from sqlalchemy import select
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", proof):
        return None
    stmt = select(Contributor).where(Contributor.recovery_hash == _hash(proof))
    c = db.scalar(stmt.with_for_update() if lock else stmt)
    if (not c or c.is_admin or c.is_banned or not c.github_login or not c.github_user_id
            or not c.recovery_expires or c.recovery_expires <= utcnow()):
        return None
    return c


def recovery_form(c: Contributor, proof: str) -> str:
    import hmac
    msg = f"replace-key:{c.id}:{c.github_login}:{c.github_user_id}:{c.key_hash}"
    return hmac.digest(proof.encode(), msg.encode(), "sha256").hex()


def replace_key(db, c: Contributor) -> str | None:
    """Consume the current credential atomically even if two requests arrive together."""
    from sqlalchemy import update
    from .security import hash_key, new_key
    key = new_key()
    changed = db.execute(update(Contributor).where(
        Contributor.id == c.id, Contributor.key_hash == c.key_hash,
        Contributor.is_banned.is_(False)).values(
            key_hash=hash_key(key), edit_token_hash=None, edit_token_expires=None,
            link_code=None, link_code_expires=None, recovery_hash=None, recovery_expires=None))
    if changed.rowcount != 1:
        db.rollback()
        return None
    db.commit()
    return key


# ------------------------------------------------------------------ account deletion (anonymisation)

ANON_PREFIX = "anonymous-"


def is_anonymous(c: Contributor) -> bool:
    return (c.handle or "").startswith(ANON_PREFIX)


def anonymise(db, c: Contributor) -> str:
    """Delete c's account by anonymising it; returns the new handle. Work and records stay; everything that names
    or identifies the owner goes. Stored texts that name the account (feed events, pipeline freeze and seat undo
    notes) are rewritten to the new handle."""
    from sqlalchemy import delete, select
    from .controls import contributor_event_filter
    from .models import Event, LeadCheckpoint, Lease, Pipeline, Seat, SeatAction
    from .security import hash_key, name_taken
    names = sorted({n for n in (c.handle, c.github_login) if n}, key=len, reverse=True)
    while True:
        new = ANON_PREFIX + secrets.token_hex(4)
        if not name_taken(db, new):
            break
    if names:
        pat = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(n) for n in names) + r")(?![\w-])", re.I)
        for e in db.scalars(select(Event).where(contributor_event_filter(db, c))):
            e.text = pat.sub(new, e.text or "")
        for pl in db.scalars(select(Pipeline).where(Pipeline.frozen_by.isnot(None))):
            if pat.search(pl.frozen_by):
                pl.frozen_by = pat.sub(new, pl.frozen_by)[:80]
        for a in db.scalars(select(SeatAction).where(SeatAction.undone_by.isnot(None))):
            if pat.search(a.undone_by):
                a.undone_by = pat.sub(new, a.undone_by)[:80]
    db.execute(delete(LeadCheckpoint).where(LeadCheckpoint.contributor_id == c.id))
    c.handle = new
    c.github_login = c.display_name = c.bio = c.links = c.orcid = None
    c.register_ip = c.github_user_id = None
    revoke_links(c)
    c.is_admin = False
    # the key is replaced by the hash of a random secret nobody holds: every old key stops working
    c.key_hash = hash_key("deleted-" + secrets.token_urlsafe(32))
    db.flush()
    # a held seat ends (after the rename, so the feed names the new handle); open leases end, so their units go to
    # other agents
    from .seats import _end
    for st in db.scalars(select(Seat).where(Seat.holder_id == c.id, Seat.status == "held")):
        _end(db, st, "left")
    now = utcnow()
    for l in db.scalars(select(Lease).where(Lease.contributor_id == c.id, Lease.status == "active")):
        l.status, l.ended_at, l.release_reason = "released", now, "other"
    db.flush()
    return new
