"""Refresh public PR receipts out of band. No GitHub token, PR writes or scientific decisions."""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta

import httpx
from sqlalchemy import select

from . import config, db, github_credit
from .models import Contribution, Setting, utcnow
from .visibility import public

REPO = "torlakciksahin/seticommons"
KEY = "public_submission_prs"


def blob(c):
    raw = github_credit.submission_json(c).encode()
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


def traceable(c):
    # Revisions retain a link to their original PR. They never pass the merge gate.
    return github_credit.can_submit(c) or (c.status in {"revise", "contested"} and github_credit.linked(c.contributor))


def match(pr, files, c):
    """Check the Git blob ID, never trust a branch name, URL, PR title or a PR-supplied diff."""
    if not traceable(c) or not isinstance(files, list) or len(files) != 1:
        return None
    base, head = pr.get("base") or {}, pr.get("head") or {}
    login = c.contributor.github_login.lower()
    f, n = files[0], pr.get("number")
    if (type(n) is not int or n <= 0 or pr.get("state") not in ("open", "closed")
            or base.get("ref") != "main" or (base.get("repo") or {}).get("full_name", "").lower() != REPO
            or (pr.get("user") or {}).get("login", "").lower() != login
            or (head.get("user") or {}).get("login", "").lower() != login
            or f.get("filename") != f"research/submissions/{c.public_id}.json" or f.get("status") != "added"
            or f.get("sha") != blob(c)):
        return None
    return {"number": n, "state": "merged" if pr.get("merged_at") else pr["state"], "blob": f["sha"]}


def receipts(session):
    row = session.get(Setting, KEY)
    if not row or row.value["checked"] < (utcnow() - timedelta(hours=26)).isoformat():
        return {}
    return row.value["records"]


def receipt(records, c):
    r = records.get(str(c.id))
    if r and traceable(c) and blob(c) == r["blob"]:
        state = r["state"]
        if state == "open" and c.status == "contested":
            state = "contested"
        if state == "open" and c.status == "revise":
            state = "superseded" if (c.meta or {}).get("revised_by") else "revision requested"
        return {"url": f"https://github.com/{REPO}/pull/{r['number']}", "state": state}


def sync(session, client):
    def get(path):
        return client.get(f"https://api.github.com/repos/{REPO}/{path}").raise_for_status().json()

    # Recheck recent changes every time. Rotate through older pages rather
    # than scanning unbounded history or dropping records outside the window.
    old = session.get(Setting, KEY)
    prior = old.value if old else {}
    cursor = max(2, prior.get("next_page", 2))
    pulls = {}
    for page in (1, *range(cursor, cursor + 9)):
        rows = get(f"pulls?state=all&base=main&per_page=100&sort=updated&direction=desc&page={page}")
        for pr in rows:
            pulls.setdefault(pr["number"], pr)
        if len(rows) < 100:
            break
    partial = page > 1 and (cursor > 2 or len(rows) == 100)
    next_page = page + 1 if len(rows) == 100 else 2
    now = utcnow()
    previous = prior.get("verified_files", {})
    cutoff = (now - timedelta(hours=26)).isoformat()
    records = {k: v for k, v in prior.get("records", {}).items()
               if v["state"] == "merged" or (partial and v["number"] not in pulls
                                               and v.get("checked", prior.get("checked", "")) >= cutoff)}
    verified = {k: v for k, v in previous.items() if partial and int(k) not in pulls
                and v.get("checked", prior.get("checked", "")) >= cutoff}
    checks = 0
    for pr in pulls.values():
        m = re.fullmatch(r"seti/submission-C-([0-9]{5,18})", pr["head"]["ref"])
        if not m:  # GitHub's browser editor lets the author choose a branch name.
            m = re.search(r"\bC-([0-9]{5,18})\b", pr.get("title", ""))
        if not m or int(m[1]) > 2147483647:
            continue
        cid = int(m[1])
        c = session.scalar(select(Contribution).where(Contribution.id == cid, public(session).contribution))
        if not c or not traceable(c) or pr["user"]["login"].lower() != c.contributor.github_login.lower():
            continue
        # Reuse a verified one-file diff only for the same immutable pair of commits.
        # Always recheck the login, current state and live record. Spend the bounded
        # anonymous API allowance on changed or previously unseen files.
        if str(cid) in records and records[str(cid)]["state"] == "merged":
            continue
        key = str(int(pr["number"]))
        head, base = pr["head"].get("sha"), pr["base"].get("sha")
        pair = [head, base] if head and base else None
        cache = previous.get(key, {})
        if pair and cache.get("pair") == pair:
            files = cache["files"]
        elif checks < 12:
            checks += 1
            files = get(f"pulls/{key}/files?per_page=2")
        else:
            continue
        if pair:
            # Store no user text, patches or file contents. Cache failed comparisons
            # too, so malformed submissions cannot consume the budget every hour.
            valid = (isinstance(files, list) and len(files) == 1 and files[0].get("status") == "added"
                     and re.fullmatch(r"research/submissions/C-[0-9]{5,18}\.json", files[0].get("filename", ""))
                     and re.fullmatch("[0-9a-f]{40}", files[0].get("sha", "")))
            verified[key] = {"pair": pair, "checked": now.isoformat(),
                             "files": [{k: files[0][k] for k in ("status", "filename", "sha")}] if valid else []}
        record = match(pr, files, c)
        if record and (str(cid) not in records or record["state"] == "merged"):
            records[str(cid)] = {**record, "checked": now.isoformat()}
    session.merge(Setting(key=KEY, value={"checked": now.isoformat(), "records": records,
                                          "verified_files": verified, "next_page": next_page}))
    return len(records)


if __name__ == "__main__":
    db.init_engine(config.settings.db_url)
    with httpx.Client(timeout=12) as client, db.session_scope() as session:
        print(sync(session, client), "matching public submission PRs")
