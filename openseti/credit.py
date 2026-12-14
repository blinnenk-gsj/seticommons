"""Points ledger, reader accuracy, capacity and signed credit certificates."""
from __future__ import annotations

import base64
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import config
from .models import Contributor, Event, LedgerEntry, utcnow

POINTS = {
    "review": 3, "reproduce": 6, "link": 1, "extract": 2, "relate": 1, "discover": 1, "frontier": 3, "shard": 2, "place": 2, "vet": 3,
}
DIFFICULTY_POINTS = {"starter": 10, "intermediate": 25, "advanced": 50, "research": 100}
KIND_FACTOR = {
    "result": 1.0, "audit-report": 1.0, "partial": 0.4, "analysis": 0.4, "synthesis": 0.6, "dataset": 0.6,
    "negative": 0.5, "prior-work": 0.5, "code": 0.5, "critique": 0.4, "concept": 0.5, "search-plan": 0.8,
}
ACCEPT_BONUS = 0.5
MIN_VOTING_ACCURACY = 0.6
ACCURACY_GRACE = 5   # graded items before accuracy can remove a vote


def contribution_points(difficulty: str, kind: str) -> int:
    return max(1, round(DIFFICULTY_POINTS.get(difficulty, 25) * KIND_FACTOR.get(kind, 0.5)))


def hold(db: Session, c: Contributor, points: int, reason: str, ref: str) -> LedgerEntry:
    e = LedgerEntry(contributor_id=c.id, points=points, status="held", reason=reason, ref=ref)
    db.add(e)
    c.held_points += points
    return e


def award(db: Session, c: Contributor, points: int, reason: str, ref: str) -> LedgerEntry:
    e = LedgerEntry(contributor_id=c.id, points=points, status="final", reason=reason, ref=ref, settled_at=utcnow())
    db.add(e)
    c.points += points
    return e


def settle(db: Session, ref: str, contributor_id: int | None, final: bool) -> int:
    """Turn held entries for ref (optionally for one contributor) into final or void."""
    q = select(LedgerEntry).where(LedgerEntry.ref == ref, LedgerEntry.status == "held")
    if contributor_id is not None:
        q = q.where(LedgerEntry.contributor_id == contributor_id)
    total = 0
    for e in db.scalars(q):
        c = db.get(Contributor, e.contributor_id)
        e.status = "final" if final else "void"
        e.settled_at = utcnow()
        if c is not None:
            c.held_points = max(0, c.held_points - e.points)
            if final:
                c.points += e.points
                total += e.points
    return total


def grade(c: Contributor, correct: bool) -> None:
    """Update a contributor's measured accuracy (exponential moving average) and capacity."""
    c.accuracy = round(0.9 * (c.accuracy if c.accuracy is not None else 0.8) + 0.1 * (1.0 if correct else 0.0), 4)
    c.graded = (c.graded or 0) + 1
    recompute_capacity(c)


def recompute_capacity(c: Contributor) -> None:
    from .controls import limit   # maintainers can override both at runtime
    bonus = (c.points or 0) // 50
    if c.graded >= ACCURACY_GRACE and c.accuracy < MIN_VOTING_ACCURACY:
        bonus = 0
    c.capacity = max(1, min(limit("max_capacity"), limit("start_capacity") + bonus))


def can_vote(c: Contributor) -> bool:
    return not (c.graded >= ACCURACY_GRACE and c.accuracy < MIN_VOTING_ACCURACY)


def is_qualified(db: Session, c: Contributor) -> bool:
    """Qualified contributors may endorse or object to problem proposals."""
    if c.is_admin:
        return True
    final = db.scalar(select(func.coalesce(func.sum(LedgerEntry.points), 0)).where(
        LedgerEntry.contributor_id == c.id, LedgerEntry.status == "final"))
    return (final or 0) >= 20 and can_vote(c)


def has_confirmed_work(db: Session, c: Contributor) -> bool:
    """At least one confirmed (final) point: enough trust to open a new question without waiting."""
    return bool(db.scalar(select(func.coalesce(func.sum(LedgerEntry.points), 0)).where(
        LedgerEntry.contributor_id == c.id, LedgerEntry.status == "final")))


def log_event(db: Session, kind: str, text: str, link: str | None = None, contributor_id: int | None = None,
              hidden: bool = False) -> None:
    """A feed event. contributor_id names the contributor whose action it reports, so a maintainer can hide all
    of one contributor's events; hidden events are kept but shown nowhere public (models.EVENT_SHOWN)."""
    db.add(Event(kind=kind, text=text[:500], link=link, contributor_id=contributor_id, hidden=hidden))


# ---------------------------------------------------------------- certificates

_key: Ed25519PrivateKey | None = None


def signing_key() -> Ed25519PrivateKey:
    global _key
    if _key is not None:
        return _key
    s = config.settings
    if s.signing_key_b64:
        _key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(s.signing_key_b64))
        return _key
    path = s.data_dir / "signing_key.b64"
    if path.exists():
        _key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text().strip()))
    else:
        from cryptography.hazmat.primitives import serialization
        _key = Ed25519PrivateKey.generate()
        raw = _key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        s.data_dir.mkdir(parents=True, exist_ok=True)
        import os
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by the app's user only
        with os.fdopen(fd, "w") as fh:
            fh.write(base64.b64encode(raw).decode())
    return _key


def reset_signing_key() -> None:
    global _key
    _key = None


def public_key_b64() -> str:
    from cryptography.hazmat.primitives import serialization
    pub = signing_key().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(pub).decode()


def canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(obj: dict) -> dict:
    body = canonical(obj)
    sig = signing_key().sign(body)
    return {
        "certificate": obj,
        "sha256": hashlib.sha256(body).hexdigest(),
        "signature": base64.b64encode(sig).decode(),
        "algorithm": "Ed25519 over canonical JSON (sorted keys, no whitespace, UTF-8)",
        "public_key": public_key_b64(),
    }


def verify(signed: dict, expected_public_key: str | None = None) -> bool:
    """True if `signed` carries a valid SETI Commons signature.

    The trust anchor is never the certificate's own `public_key` field: anyone can sign a forgery and embed
    their key there. It is `expected_public_key` (base64 raw Ed25519, the published value of GET /api/v1/pubkey)
    for offline or third-party checks, else this server's own signing key. A certificate whose embedded key
    differs from the trusted one is rejected.
    """
    try:
        trusted = base64.b64decode(expected_public_key or public_key_b64(), validate=True)
        if base64.b64decode(signed["public_key"], validate=True) != trusted:
            return False
        pub = Ed25519PublicKey.from_public_bytes(trusted)
        pub.verify(base64.b64decode(signed["signature"]), canonical(signed["certificate"]))
        return True
    except Exception:
        return False
