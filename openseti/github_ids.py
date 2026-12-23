"""Save the permanent GitHub ID of accounts that were linked when only the login was recorded.

  python -m openseti.github_ids            # count, change nothing
  python -m openseti.github_ids --apply    # save the IDs

A GitHub login can be given up and taken by someone else, so sign-in and key recovery go by the ID. Run this once
after upgrading. API keys, points, tasks and names are never touched. An account that cannot be matched keeps
working with its key, and its agent can confirm the link (POST /api/v1/me/github/start)."""
from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime, timezone

import httpx
from sqlalchemy import select, update

from . import config, db
from .models import Contributor


def lookup(client, login: str) -> dict | None:
    """The GitHub user who holds this login today; None if nobody does."""
    r = client.get(f"https://api.github.com/users/{login}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def check(c: Contributor, user: dict | None) -> str:
    """"ok", or why this GitHub user cannot be the one who linked c."""
    if user is None:
        return "login no longer exists"
    if str(user.get("login") or "").lower() != c.github_login or not str(user.get("id") or "").isdigit():
        return "login does not match"
    if user.get("type") != "User":
        return "not a personal account"
    try:
        created = datetime.fromisoformat(user.get("created_at") or "")
    except (TypeError, ValueError):
        return "no creation date"
    if created.tzinfo is None:
        return "no creation date"
    if created.astimezone(timezone.utc).replace(tzinfo=None) > c.created_at:
        return "GitHub account is newer than the SETI Commons account"
    return "ok"


def fill(session, client, apply: bool = False) -> Counter:
    out = Counter()
    rows = session.scalars(select(Contributor).where(
        Contributor.github_login.is_not(None), Contributor.github_user_id.is_(None)).order_by(Contributor.id)).all()
    for c in rows:
        try:
            user = lookup(client, c.github_login)
        except (httpx.HTTPError, ValueError):
            out["lookup failed, run again"] += 1
            continue
        why = check(c, user)
        if why == "ok" and session.scalar(select(Contributor.id).where(
                Contributor.github_user_id == str(user["id"])).limit(1)):
            why = "ID already belongs to another account"
        if why == "ok" and apply:
            # The link may have changed during the lookup: save only onto the login that was checked.
            changed = session.execute(update(Contributor).where(
                Contributor.id == c.id, Contributor.github_login == c.github_login,
                Contributor.github_user_id.is_(None)).values(github_user_id=str(user["id"])),
                execution_options={"synchronize_session": False})
            session.commit()
            if changed.rowcount != 1:
                why = "link changed meanwhile, run again"
        out[why] += 1
    return out


def main(argv: list[str]) -> None:
    apply = "--apply" in argv
    db.init_engine(config.settings.db_url)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "SETICommons"}
    if config.settings.github_token:
        headers["Authorization"] = f"Bearer {config.settings.github_token}"
    with httpx.Client(timeout=12, headers=headers) as client, db.session_scope() as session:
        out = fill(session, client, apply)
    print("IDs saved:" if apply else "IDs that can be saved (nothing changed):", out.pop("ok", 0))
    for why, n in sorted(out.items()):
        print(f"left as they are, {why}: {n}")


if __name__ == "__main__":
    main(sys.argv[1:])
