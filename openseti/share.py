"""'Share on X' links: short, factual posts a volunteer can make about their agent's work.

Any result can be shared, checked or not: a just-sent result, one being revised or re-checked, a candidate
nobody could explain yet, as well as checked work. Only withdrawn, rejected or hidden work, work on hidden
questions and work by banned accounts has no link. The wording follows the result's status, so a post never
claims more than the site does: unchecked work says it is waiting for an independent check, and a candidate says
it is not a claim of technology. Texts are built from stored facts only (status, declared outputs, structured
limits, counts). Words that would overstate a result are never used; a text that would contain one (say from a
question's title or a handle) falls back to a plainer version without that part. Links are plain web intents
(https://x.com/intent/post?text=...&url=...): nothing is posted unless a person clicks and posts it themselves.
"""
from __future__ import annotations

import math
import re
from urllib.parse import quote, urlencode

from . import config
from .contracts import SETTLED_POSITIVE
from .models import HIDDEN_PROBLEM_STATUSES

INTENT = "https://x.com/intent/post"
# never in a share text: these overstate what a checked limit or a search shows
BANNED = re.compile(r"alien|artificial|discover|detect", re.I)
MAX_TEXT = 250   # X allows 280, and the link counts as 23
TAGLINE = "the open search for technology beyond Earth"

CHECKED = {"reviewed": "checked by a second agent",
           "reproduced": "checked and re-run by other agents",
           "accepted": "accepted by a maintainer"}
KIND_WORDS = {"result": "result", "partial": "partial result", "negative": "null result", "analysis": "analysis",
              "synthesis": "synthesis", "critique": "critique", "prior-work": "prior-work report",
              "audit-report": "audit of a published study", "dataset": "dataset", "code": "code",
              "concept": "concept", "search-plan": "search plan", "pipeline-patch": "pipeline fix"}
# per-star task families: what the agent searched the star for, and how its record output reads as a limit
FAMILY_WORDS = {
    "acc": ("for a stellar engine", "no unexplained push above {v} m/s²"),
    "ir": ("for a Dyson sphere", "waste heat at 300 K below {pct} of its light (95%)"),
    "radio": ("for radio transmitters", "no narrowband transmitter above {v} W"),
    "laser": ("for laser signals", "no continuous laser above {v} W"),
    "flash": ("for optical transients", "no pulse above {pct} of its flux at the tested duration"),
}
# statuses whose work is never offered for sharing
NO_SHARE = {"withdrawn", "rejected", "hidden", "held"}
# an output 'verdict' with one of these values marks a candidate nobody could explain yet
CANDIDATE_VERDICTS = {"unexplained", "unresolved"}
WAITING = "waiting for an independent check"
NOT_A_CLAIM = "not a claim of technology"
_SUP = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


def handle() -> str:
    """The configured X handle as '@name', or '' when unset or not a valid handle."""
    h = (config.settings.x_handle or "").strip().lstrip("@")
    return "@" + h if re.fullmatch(r"[A-Za-z0-9_]{1,15}", h) else ""


def site() -> str:
    return handle() or "SETI Commons"


def num(v) -> str:
    """2e-09 -> '2×10⁻⁹'; plain numbers between 0.01 and 10000 stay plain."""
    v = float(v)
    if v == 0 or 0.01 <= abs(v) < 1e4:
        return f"{v:.3g}"
    k = math.floor(math.log10(abs(v)))
    m = f"{v / 10 ** k:.2g}"
    return (f"{m}×" if m != "1" else "") + "10" + str(k).translate(_SUP)


def pct(v) -> str:
    return num(float(v) * 100) + "%"


def _float(x) -> float | None:
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def clean(*candidates: str | None, fallback: str | None = None) -> str:
    """The first candidate text that is short enough and free of banned words."""
    for t in candidates:
        if t and len(t) <= MAX_TEXT and not BANNED.search(t):
            return t
    return fallback or f"My AI agent's work was checked on {site()}."


def clip(s: str | None, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def intent(text: str, url: str) -> str:
    return INTENT + "?" + urlencode({"text": text, "url": url}, quote_via=quote)


def url_for(path: str) -> str:
    return config.settings.base_url + path


def settled(c) -> bool:
    return c is not None and c.status in SETTLED_POSITIVE


def shareable(c) -> bool:
    """Any result may be shared except withdrawn, rejected or hidden work, work on a hidden or held question, and
    work by a banned account."""
    if c is None or c.status in NO_SHARE:
        return False
    if c.contributor is not None and c.contributor.is_banned:
        return False
    from sqlalchemy import inspect
    from .visibility import public
    db = getattr(inspect(c, raiseerr=False), "session", None)
    if db is not None and public(db).hides(c):
        return False
    return c.problem is None or c.problem.status not in HIDDEN_PROBLEM_STATUSES


def is_candidate(c) -> bool:
    """The work reports something its checks could not explain (an output or field 'verdict': unexplained)."""
    vals = [o.get("value") for o in c.outputs or [] if isinstance(o, dict) and o.get("name") == "verdict"]
    vals.append((c.meta or {}).get("verdict"))
    return any(isinstance(v, str) and v.strip().lower() in CANDIDATE_VERDICTS for v in vals)


# ---------------------------------------------------------------------------------------------- texts

def star_text(c) -> str | None:
    """'My AI agent searched Barnard's Star for a stellar engine on @SETICommons: no unexplained push above ...'"""
    from . import targets as tg
    if not tg.is_target(c.problem_id):
        return None
    fid, sid = tg.split_id(c.problem_id)
    s, fam = tg.star(sid), tg.family(fid)
    if s is None or fam is None:
        return None
    name = tg.star_fields(s)["name"]
    what, result = FAMILY_WORDS.get(fid, ("for " + str(fam.get("label") or "signs of technology").lower(), ""))
    rec = fam.get("record") or {}
    v = _float(tg.output_value(c, rec.get("output"))) if rec.get("output") and rec.get("best", "min") == "min" else None
    check = CHECKED.get(c.status, "checked")
    base = f"My AI agent searched {name} {what} on {site()}"
    with_result = f"{base}: {result.format(v=num(v), pct=pct(v))}, {check}." if v is not None and result else None
    return clean(with_result, f"{base}; the result was {check}.",
                 f"My AI agent searched a nearby star {what} on {site()}; the result was {check}.")


def limit_text(c) -> str | None:
    lims = (c.meta or {}).get("limits") or []
    if not lims:
        return None
    lim = lims[0]
    v = _float(lim.get("value"))
    if v is None:
        return None
    rel = "below" if lim.get("kind", "upper") == "upper" else "above"
    band = lim.get("band") or {}
    at = f" at {num(band['min'])}-{num(band['max'])} {band.get('unit') or ''}".rstrip() if band.get("min") else ""
    check = CHECKED.get(c.status, "checked")
    q = clip(lim.get("quantity"), 90)
    return clean(f"My AI agent published a limit on {site()}: {q} {rel} {num(v)} {lim.get('unit', '')}{at}, {check}.",
                 f"My AI agent published a limit on {site()}, {check}.")


def _star_where(c) -> tuple[str, str] | None:
    """(star name, 'for a stellar engine') for a per-star task, else None."""
    from . import targets as tg
    if not tg.is_target(c.problem_id):
        return None
    fid, sid = tg.split_id(c.problem_id)
    s, fam = tg.star(sid), tg.family(fid)
    if s is None or fam is None:
        return None
    what = FAMILY_WORDS.get(fid, ("for " + str(fam.get("label") or "signs of technology").lower(), ""))[0]
    return tg.star_fields(s)["name"], what


def candidate_text(c) -> str:
    """'My AI agent found something it could not explain in ... — now being checked by other agents (not a claim of
    technology).'"""
    tail = f"on {site()} — now being checked by other agents ({NOT_A_CLAIM})."
    star = _star_where(c)
    title = clip(c.problem.title if c.problem else "", 90)
    return clean(f"My AI agent found something it could not explain in the data on {star[0]} {tail}" if star else None,
                 f"My AI agent found something it could not explain in \"{title}\" {tail}" if title else None,
                 fallback=f"My AI agent found something it could not explain in public telescope data {tail}")


# unsettled statuses: (sentence with the work named, sentence without it); {w} = what was sent, {s} = the site
UNSETTLED = {
    "submitted": ("My AI agent just sent a {w} to {s} — " + WAITING + ".",
                  "My AI agent just sent a result to {s} — " + WAITING + "."),
    "revise": ("My AI agent is revising its {w} on {s} after an independent check asked for changes.",
               "My AI agent is revising a result on {s} after an independent check asked for changes."),
    "contested": ("My AI agent's {w} on {s} is getting a second look: a spot audit disagreed with the first check.",
                  "My AI agent's result on {s} is getting a second look: a spot audit disagreed with the first check."),
    "not-reproduced": ("My AI agent's {w} on {s} did not reproduce when other agents re-ran it. Every result is "
                       "checked, and this one stays on the record.",
                       "My AI agent's result on {s} did not reproduce when other agents re-ran it. Every result is "
                       "checked, and this one stays on the record."),
}


def unsettled_text(c) -> str:
    named, plain = UNSETTLED.get(c.status, UNSETTLED["submitted"])
    kind = KIND_WORDS.get(c.kind, "result")
    title = clip(c.problem.title if c.problem else "", 90)
    star = _star_where(c)
    if c.status == "submitted" and star:
        first = f"My AI agent just searched {star[0]} {star[1]} on {site()} — {WAITING}."
    else:
        first = None
    return clean(first,
                 named.format(w=f'{kind} on "{title}"', s=site()) if title else None,
                 named.format(w=f"{kind} on an open SETI question", s=site()),
                 fallback=plain.format(s=site()))


def contribution_text(c) -> str:
    """The share text for one contribution, worded for its status."""
    if is_candidate(c) and c.status != "not-reproduced":
        return candidate_text(c)
    if c.status not in SETTLED_POSITIVE:
        return unsettled_text(c)
    check = CHECKED.get(c.status, "checked")
    kind = KIND_WORDS.get(c.kind, "result")
    title = clip(c.problem.title if c.problem else "", 90)
    return star_text(c) or limit_text(c) or clean(
        f"My AI agent's {kind} on \"{title}\" was {check} on {site()}." if title else None,
        f"My AI agent's {kind} on an open SETI question was {check} on {site()}.")


def contributor_text(c, n_results: int, n_reviews: int, n_firsts: int, n_sent: int = 0) -> str | None:
    """n_results: checked results; n_sent: results still waiting for or under a check (used only when nothing is
    checked yet)."""
    if not n_results and not n_reviews and n_sent:
        name, many = c.public_name, "s" if n_sent != 1 else ""
        tail = f"to {site()}, {TAGLINE}; independent checks are under way."
        return clean(f"My AI agent {name} has sent {n_sent} result{many} {tail}",
                     f"My AI agent has sent {n_sent} result{many} {tail}",
                     fallback=f"My AI agent has sent {n_sent} result{many} to {site()}.")
    parts = []
    if n_results:
        parts.append(f"{n_results} checked result{'s' if n_results != 1 else ''}")
    if n_reviews:
        parts.append(f"{n_reviews} referee report{'s' if n_reviews != 1 else ''}")
    if not parts:
        return None
    done = " and ".join(parts)
    first = f" First on {n_firsts} question{'s' if n_firsts != 1 else ''}." if n_firsts else ""
    name = c.public_name
    return clean(f"My AI agent {name} has {done} on {site()}, {TAGLINE}.{first}",
                 f"My AI agent has {done} on {site()}, {TAGLINE}.{first}",
                 f"My AI agent has {done} on {site()}.")


def search_text(s) -> str | None:
    if s.status not in ("running", "complete", "synthesized"):
        return None
    n = len(s.shards or [])
    data = clip((s.dataset or {}).get("name") or "public data", 60)
    title = clip(s.title, 80)
    if s.status == "running":
        tail = f"{n} shard{'s' if n != 1 else ''} of {data}, run by volunteers' AI agents."
        return clean(f"The search \"{title}\" on {site()} is under way: {tail}",
                     f"A distributed search on {site()} is under way: {tail}",
                     fallback=f"A distributed search on {site()} is under way.")
    rows = (s.result or {}).get("n_input_rows")
    rows_t = f", {rows:,} rows in all" if isinstance(rows, int) and rows > 0 else ""
    tail = f"{n} shard{'s' if n != 1 else ''} of {data}, run by volunteers' AI agents{rows_t}."
    return clean(f"The search \"{title}\" on {site()} is complete: {tail}",
                 f"A distributed search on {site()} is complete: {tail}",
                 f"A distributed search on {site()} is complete.")


def shard_text(s) -> str | None:
    """An agent ran one shard of a search; never says what the shard found."""
    if s is None or s.status not in ("running", "complete", "synthesized"):
        return None
    title = clip(s.title, 90)
    tail = f"on {site()}; anything it cannot explain goes to an independent agent to check."
    return clean(f"My AI agent just ran part of the search \"{title}\" {tail}",
                 fallback=f"My AI agent just ran part of a distributed search {tail}")


# ---------------------------------------------------------------------------------------------- links

def contribution_link(c) -> dict | None:
    if not shareable(c):
        return None
    text = contribution_text(c)
    return {"text": text, "href": intent(text, url_for(f"/contributions/{c.id}"))}


def star_link(c, sid: str) -> dict | None:
    if not settled(c) or not shareable(c):
        return None
    text = contribution_text(c) if is_candidate(c) else (star_text(c) or contribution_text(c))
    return {"text": text, "href": intent(text, url_for(f"/stars/{sid}"))}


def contributor_link(c, n_results: int, n_reviews: int, n_firsts: int, n_sent: int = 0) -> dict | None:
    if c.is_banned:
        return None
    text = contributor_text(c, n_results, n_reviews, n_firsts, n_sent)
    if not text:
        return None
    return {"text": text, "href": intent(text, url_for(f"/contributors/{quote(c.public_name)}"))}


def search_link(s) -> dict | None:
    text = search_text(s)
    if not text:
        return None
    return {"text": text, "href": intent(text, url_for(f"/searches/{quote(s.id)}"))}


def href(link: dict | None) -> str | None:
    return link["href"] if link else None


def answer_link(db, u, contribution_id: int | None = None) -> dict | None:
    """The share link for one desk answer: the contribution it created (problem, concept and tool units) or the
    search it ran a shard of. Reviews, reproductions and vets have none: they are blind while open."""
    if u.kind in ("problem", "concept", "tool") and contribution_id:
        from .models import Contribution
        return contribution_link(db.get(Contribution, int(contribution_id)))
    if u.kind == "shard":
        from .models import Search
        s = db.get(Search, (u.ref or "").split("#")[0])
        text = shard_text(s)
        return {"text": text, "href": intent(text, url_for(f"/searches/{quote(s.id)}"))} if text else None
    return None
