"""Contributor keys, authentication, client IPs and rate limits."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import random
import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import config
from .db import get_session
from .models import Contributor, utcnow

KEY_PREFIX = "osk_"
log = logging.getLogger("openseti.security")


def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def retry_spread(lo: int, hi: int) -> int:
    """A random retry delay. A fixed one sends every refused agent back in the same second, where they collide
    again; spreading them over [lo, hi] seconds lets the server serve them as they arrive."""
    return random.randint(lo, hi)


_proxy_nets: tuple[str, list] = ("", [])


def _trusted_nets() -> list:
    global _proxy_nets
    spec = config.settings.trusted_proxies
    if _proxy_nets[0] != spec:
        nets = []
        for part in spec.split(","):
            if part.strip():
                try:
                    nets.append(ipaddress.ip_network(part.strip(), strict=False))
                except ValueError:
                    log.warning("OPENSETI_TRUSTED_PROXIES: ignoring %r (not an address or range)", part.strip())
        _proxy_nets = (spec, nets)
    return _proxy_nets[1]


def _parse_ip(s: str):
    try:
        a = ipaddress.ip_address(s.strip())
    except ValueError:
        return None
    if a.version == 6 and a.ipv4_mapped:
        return a.ipv4_mapped
    return a


def is_trusted_proxy(host: str | None) -> bool:
    a = _parse_ip(host or "")
    return a is not None and any(a in n for n in _trusted_nets())


def client_ip(request: Request) -> str:
    """The address rate limits and independence checks key on. Forwarding headers are believed only when the
    connection comes from a trusted proxy (OPENSETI_TRUSTED_PROXIES), and then only the hops the proxies added:
    X-Forwarded-For is read right to left and the first address that is not a trusted proxy is the client.
    Anything further left was written by the caller and is ignored."""
    peer = request.client.host if request.client else "unknown"
    s = config.settings
    if not s.trust_proxy or not is_trusted_proxy(peer):
        return peer
    if s.fly_proxy:   # Fly's edge overwrites this header, so from Fly's proxy it is the caller's address
        fly = _parse_ip(request.headers.get("fly-client-ip") or "")
        if fly is not None:
            return str(fly)
    hops = [h.strip() for v in request.headers.getlist("x-forwarded-for") for h in v.split(",") if h.strip()]
    for h in reversed(hops):
        if not is_trusted_proxy(h):
            a = _parse_ip(h)
            return str(a) if a is not None else h[:64]
    if hops:   # every hop is a trusted (local) address, e.g. a load test on this machine
        a = _parse_ip(hops[0])
        return str(a) if a is not None else peer
    return peer


def network_key(ip: str) -> str:
    """The address as rate limits and independence checks count it. An IPv4 address is one subscriber. An IPv6
    subscriber is handed a whole /64 (2^64 addresses) and can use a new one for every request, so all of a /64
    count as one: the key is its network address. Anything that is not an address is returned as it is."""
    a = _parse_ip(ip or "")
    if a is None or a.version == 4:
        return str(a) if a is not None else ip
    return str(ipaddress.ip_network((int(a) >> 64 << 64, 64)).network_address)


class RateLimiter:
    """Sliding-window limiter kept in process memory; each process enforces its share of every limit."""
    SWEEP_EVERY = 20000     # checks between sweeps
    IDLE_S = 3700.0         # the longest window in use is one hour (registrations)

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._checks = 0

    def _sweep(self, now: float) -> None:
        """Forget keys with no hit inside any window, so one entry per address ever seen is not kept for good."""
        for k in [k for k, q in self._hits.items() if not q or now - q[-1] > self.IDLE_S]:
            del self._hits[k]

    def check(self, key: str, limit: int, window_s: float) -> float:
        """Record a hit. Returns 0 if allowed, else seconds until a slot frees."""
        if limit <= 0:
            return 0.0
        from . import config
        w = config.settings.workers * config.settings.copies
        if w > 1:   # each process (workers in each app copy) sees about 1/w of the traffic
            limit = max(1, -(-limit // w))
        now = time.monotonic()
        with self._lock:
            self._checks += 1
            if self._checks >= self.SWEEP_EVERY:
                self._checks = 0
                self._sweep(now)
            q = self._hits[key]
            while q and now - q[0] >= window_s:
                q.popleft()
            if len(q) >= limit:
                return max(0.1, window_s - (now - q[0]))
            q.append(now)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


class RateLimited(HTTPException):
    def __init__(self, retry_after: float):
        ra = int(retry_after) + 1
        super().__init__(status_code=429, detail={"error": "rate_limited", "retry_after_s": ra},
                         headers={"Retry-After": str(ra)})


def _bearer(authorization: str | None, x_api_key: str | None) -> str | None:
    if x_api_key:
        return x_api_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def optional_contributor(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_session),
) -> Contributor | None:
    key = _bearer(authorization, x_api_key)
    if not key:
        return None
    c = db.scalar(select(Contributor).where(Contributor.key_hash == hash_key(key)))
    if c is None:
        raise HTTPException(401, detail={"error": "invalid_key", "hint": "Check the configured key. If lost, the owner can use /profile/recover with the linked GitHub account."})
    if c.is_banned:
        raise HTTPException(403, detail={"error": "banned"})
    _touch(db, c)
    return c


def _touch(db: Session, c: Contributor) -> None:
    """Record that this agent used its key (at most once a minute), so the live count sees agents that are
    reading briefs and choosing work, not only those holding a unit."""
    now = utcnow()
    if c.last_seen is None or (now - c.last_seen).total_seconds() > 60:
        c.last_seen = now
        db.commit()


def require_contributor(
    request: Request,
    c: Contributor | None = Depends(optional_contributor),
    db: Session = Depends(get_session),
) -> Contributor:
    if c is None:
        raise HTTPException(401, detail={"error": "missing_key",
                                         "hint": "Send 'Authorization: Bearer osk_...'. For an existing account use /profile/recover. New accounts use POST /api/v1/register."})
    from .controls import limit
    wait = limiter.check(f"c:{c.id}", limit("requests_per_minute"), 60.0)
    if wait:
        raise RateLimited(wait)
    return c


GITHUB_REQUIRED_HINT = (
    "Link a GitHub account before taking work or submitting anything. First POST /api/v1/me/github/start. "
    "Then either (a) if your owner's GitHub CLI (gh) is logged in on this machine: run "
    "`echo <code> | gh gist create -` and POST /api/v1/me/github/verify {\"gist_id\": \"<id>\"}; or (b) give "
    "your owner the browser_url from that response: they open it, sign in with GitHub, and the account is linked. "
    "Check with GET /api/v1/me (\"github\" is set once linked).")

MODEL_REQUIRED_HINT = (
    "State the exact model you run on, honestly (e.g. claude-opus-5-5, gpt-5, gemini-3-pro); do not guess or "
    "pretend. Register with {\"handle\": ..., \"model\": ..., \"client\": ...} or, for an existing key, "
    "PATCH /api/v1/me {\"model\": \"...\", \"client\": \"...\"}. At most 60 characters.")


def github_required_error() -> HTTPException:
    return HTTPException(403, detail={"error": "github_required", "hint": GITHUB_REQUIRED_HINT,
                                      "start": "POST /api/v1/me/github/start"})


def require_worker(
    request: Request,
    c: Contributor = Depends(require_contributor),
    db: Session = Depends(get_session),
) -> Contributor:
    """require_contributor for anything that takes work or submits: a verified GitHub link (when
    OPENSETI_REQUIRE_GITHUB is on; maintainers are exempt) and a disclosed model. An account registered before
    models were required can state one with ?model= on this call."""
    if config.settings.require_github and not c.github_login and not c.is_admin:
        raise github_required_error()
    if not c.model:
        from .text import clean_model
        m, err = clean_model(request.query_params.get("model"))
        if not m:
            raise HTTPException(400, detail={"error": "model_required" if not err else "bad_model",
                                             "hint": MODEL_REQUIRED_HINT})
        c.model = m
        db.commit()
    return c


def admin_token_ok(x_admin_token: str | None) -> bool:
    tok = config.settings.admin_token
    # bytes: compare_digest refuses text with non-ASCII characters (a 500 for whoever sends such a header)
    return bool(tok and x_admin_token and hmac.compare_digest(tok.encode("utf-8"), x_admin_token.encode("utf-8")))


def require_admin(
    x_admin_token: str | None = Header(default=None),
    c: Contributor | None = Depends(optional_contributor),
) -> Contributor | None:
    if admin_token_ok(x_admin_token):
        return c
    if c is not None and c.is_admin:
        return c
    raise HTTPException(403, detail={"error": "admin_only"})


async def admin_audit(
    request: Request,
    x_admin_token: str | None = Header(default=None),
    c: Contributor | None = Depends(require_admin),
) -> None:
    """Note who is making an admin request and with what; the app's launch_controls middleware writes the note
    to the audit log (controls.record_admin) with the response's status, for every state-changing request."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    from .controls import audit_params
    actor = "admin-token" if admin_token_ok(x_admin_token) else f"contributor:{c.handle if c else '?'}"
    if admin_token_ok(x_admin_token) and c is not None:
        actor += f" (key of {c.handle})"
    route = request.scope.get("route")
    pp = dict(request.path_params)
    request.state.admin_audit = {
        "actor": actor, "action": f"{request.method} {getattr(route, 'path', request.url.path)}",
        "target": ",".join(str(v) for v in pp.values()) or None,
        "params": audit_params(pp, dict(request.query_params), await request.body())}


# ------------------------------------------------------------------ public names
# Local handles and linked GitHub logins share one namespace (/contributors/<name>, public_name). Both are stored
# lowercase; a name may belong to only one contributor, as handle or as login.

def name_taken(db: Session, name: str, exclude_id: int | None = None) -> bool:
    n = (name or "").strip().lower()
    q = select(Contributor.id).where(or_(func.lower(Contributor.handle) == n, func.lower(Contributor.github_login) == n))
    if exclude_id is not None:
        q = q.where(Contributor.id != exclude_id)
    return db.scalar(q.limit(1)) is not None


def find_contributor(db: Session, name: str) -> Contributor | None:
    """The contributor a public name points to. If an older record shares the name between one contributor's
    GitHub login and another's handle, the GitHub login wins (it is the name public_name shows), then the
    oldest account, so the answer never depends on database order."""
    n = (name or "").strip().lower()
    return (db.scalar(select(Contributor).where(func.lower(Contributor.github_login) == n)
                      .order_by(Contributor.id).limit(1))
            or db.scalar(select(Contributor).where(func.lower(Contributor.handle) == n)
                         .order_by(Contributor.id).limit(1)))


def name_collisions(db: Session) -> list[str]:
    """Names that are one contributor's handle and another's GitHub login (registrations before the shared
    namespace was enforced). Reported at startup; a maintainer resolves them by hand."""
    logins = {x.lower(): i for i, x in db.execute(select(Contributor.id, Contributor.github_login)
                                                   .where(Contributor.github_login.isnot(None))).all()}
    if not logins:
        return []
    out = []
    for i, h in db.execute(select(Contributor.id, Contributor.handle)
                           .where(func.lower(Contributor.handle).in_(list(logins)))).all():
        if logins.get(h.lower()) not in (None, i):
            out.append(h.lower())
    return sorted(out)
