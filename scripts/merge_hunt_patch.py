#!/usr/bin/env python
"""Merge seed/maps/<hunt>_patch.yaml into seed/channels.yaml (and seed/retired.yaml).

A patch may hold: add_questions [{id, headline, hook}], rewrite [{id, headline, hook}], next_moves [ids],
target {value, unit, why}, retire [{id, why, merged_into?}]. A patch for a hunt not yet in channels.yaml must
carry channel {title, hunt, why_now, unit, target, target_why?, datasets?}; existing [{id, headline, hook}] moves
questions from background into the hunt. Retired ids are removed from every seed file and
from channels.yaml, and appended to retired.yaml. Comments above each channel's target are kept as target_why.

Usage: .venv/Scripts/python scripts/merge_hunt_patch.py radio lasers ...   (add --dry to only report)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

SEED = Path(__file__).resolve().parent.parent / "seed"


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper, s):
    if "\n" in s:
        s = "\n".join(line.rstrip() for line in s.split("\n"))
        return dumper.represent_scalar("tag:yaml.org,2002:str", s, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", s)


_Dumper.add_representer(str, _str)


def target_comments(text: str) -> dict[str, str]:
    out, cid, buf = {}, None, []
    for line in text.split("\n"):
        m = re.match(r"^- id: ([a-z0-9-]+)\s*$", line)
        if m:
            cid, buf = m.group(1), []
            continue
        s = line.strip()
        if s.startswith("#") and cid:
            buf.append(s.lstrip("# ").strip())
        elif s.startswith("target:") and cid and buf:
            out[cid] = " ".join(buf)
            buf = []
        elif s and not s.startswith("#"):
            buf = []
    return out


def cut_block(text: str, pid: str) -> tuple[str, bool]:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)- id: " + re.escape(pid) + r"\s*$", line)
        if m:
            ind, j = len(m.group(1)), i + 1
            while j < len(lines):
                s = lines[j]
                if s.strip() and (len(s) - len(s.lstrip())) <= ind:
                    break
                j += 1
            return "\n".join(lines[:i] + lines[j:]), True
    return text, False


def main(argv: list[str]) -> int:
    dry = "--dry" in argv
    hunts = [a for a in argv if not a.startswith("--")]
    cf = SEED / "channels.yaml"
    raw = cf.read_text(encoding="utf-8")
    keep = target_comments(raw)
    d = yaml.safe_load(raw)
    chans = {c["id"]: c for c in d["channels"]}
    for cid, why in keep.items():
        if cid in chans and not chans[cid].get("target_why"):
            chans[cid]["target_why"] = why
    retire_all: list[dict] = []
    for h in hunts:
        pf = SEED / "maps" / f"{h}_patch.yaml"
        p = yaml.safe_load(pf.read_text(encoding="utf-8")) or {}
        if h not in chans:
            meta = p.get("channel") or {}
            missing = [k for k in ("title", "hunt", "why_now", "unit", "target") if not meta.get(k)]
            if missing:
                print(f"  {h}: new hunt needs channel.{missing} in the patch")
                return 1
            c = {"id": h, "number": max(int(x.get("number") or 0) for x in d["channels"]) + 1,
                 "title": meta["title"], "hunt": meta["hunt"], "why_now": meta["why_now"].rstrip() + "\n",
                 "unit": meta["unit"], "target": int(meta["target"])}
            if meta.get("target_why"):
                c["target_why"] = meta["target_why"]
            c.update({"datasets": list(meta.get("datasets") or []), "next_moves": [], "questions": []})
            d["channels"].append(c)
            chans[h] = c
            print(f"{h}: new hunt #{c['number']} '{c['title']}'")
        c = chans[h]
        moved = 0
        for q in p.get("existing") or []:
            if any(x["id"] == q["id"] for x in c["questions"]):
                continue
            other = [ch["id"] for ch in d["channels"] if ch is not c and any(x["id"] == q["id"] for x in ch["questions"])]
            if other:
                print(f"  {h}: {q['id']} is in hunt {other[0]}; left there")
                continue
            d["background"] = [b for b in d["background"] if b["id"] != q["id"]]
            c["questions"].append({"id": q["id"], "headline": q["headline"], "hook": q["hook"]})
            moved += 1
        if moved:
            print(f"  {h}: {moved} existing questions moved in")
        everywhere = {q["id"] for ch in d["channels"] for q in ch["questions"]} | {b["id"] for b in d["background"]}
        added = 0
        for q in p.get("add_questions") or []:
            if q["id"] in everywhere:
                print(f"  {h}: {q['id']} already placed; skipped")
                continue
            c["questions"].append({"id": q["id"], "headline": q["headline"], "hook": q["hook"]})
            added += 1
        rew = 0
        for q in p.get("rewrite") or []:
            for x in c["questions"]:
                if x["id"] == q["id"]:
                    x.update({k: q[k] for k in ("headline", "hook") if q.get(k)})
                    rew += 1
        ids = {q["id"] for q in c["questions"]}
        if p.get("next_moves"):
            nm = [i for i in p["next_moves"] if i in ids]
            dropped = [i for i in p["next_moves"] if i not in ids]
            if dropped:
                print(f"  {h}: next_moves not in hunt, dropped: {dropped}")
            c["next_moves"] = nm
        t = p.get("target")
        if isinstance(t, dict) and t.get("value"):
            c["target"], c["unit"] = int(t["value"]), t.get("unit") or c.get("unit")
            if t.get("why"):
                c["target_why"] = t["why"]
        for r in p.get("retire") or []:
            retire_all.append({**r, "hunt": h})
        print(f"{h}: +{added} questions, {rew} rewrites, {len(c['next_moves'])} next moves, "
              f"{len(p.get('retire') or [])} to retire; now {len(c['questions'])} questions")
    ret_ids = {r["id"] for r in retire_all}
    for c in d["channels"]:
        c["questions"] = [q for q in c["questions"] if q["id"] not in ret_ids]
        c["next_moves"] = [i for i in c["next_moves"] if i not in ret_ids]
    d["background"] = [b for b in d["background"] if b["id"] not in ret_ids]
    if dry:
        return 0
    head = "\n".join(l for l in raw.split("\n")[:3] if l.startswith("#"))
    body = yaml.dump(d, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10000)
    cf.write_bytes((head + "\n" + body).encode("utf-8"))
    if retire_all:
        for f in SEED.glob("*.yaml"):
            if f.name in ("retired.yaml", "channels.yaml"):
                continue
            t0 = f.read_text(encoding="utf-8")
            t = t0
            for r in retire_all:
                t, ok = cut_block(t, r["id"])
                t = re.sub(r"^\s*- " + re.escape(r["id"]) + r"\s*\n", "", t, flags=re.M)
            if t != t0:
                f.write_bytes(t.encode("utf-8"))
        rf = SEED / "retired.yaml"
        t = rf.read_text(encoding="utf-8").rstrip("\n") + "\n"
        for r in retire_all:
            why = str(r.get("why") or "Withdrawn.").replace('"', "'")
            t += f"- id: {r['id']}\n" + (f"  merged_into: {r['merged_into']}\n" if r.get("merged_into") else "") \
                 + f'  reason: "{why}"\n'
        rf.write_bytes(t.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
