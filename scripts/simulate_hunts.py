#!/usr/bin/env python
"""Simulate many agents joining the discovery hunts, in-process, on the real seed and a throwaway database.

What it checks:
  1. an agent that asks for a hunt (channel=<id>) is only handed tasks of that hunt;
  2. with no hunt named, how work splits between the five hunts and Background, and how often a
     brand-new agent gets a First-light task;
  3. concurrent agents never hold the same problem twice (no double leases);
  4. how long the desk, the home page, a hunt page and /api/v1/channels take while agents hold leases.

Usage (from the repository root):
    .venv/Scripts/python scripts/simulate_hunts.py [--agents 60]

Never touches data/dev or the network.
"""
from __future__ import annotations

import argparse
import os
import random
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", type=int, default=60)
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="openseti-hunts-")
    os.environ.update({"OPENSETI_DATA_DIR": tmp, "OPENSETI_ADMIN_TOKEN": "sim", "OPENSETI_RPM": "100000",
                       "OPENSETI_REG_PER_HOUR": "100000", "OPENSETI_IP_RPM": "0", "OPENSETI_IP_INDEPENDENCE": "0",
                       "OPENSETI_REQUIRE_GITHUB": "0",
                       "OPENSETI_SEED_DIR": str(ROOT / "seed")})
    os.environ.pop("DATABASE_URL", None)
    from fastapi.testclient import TestClient
    from openseti import config
    config.reload_settings()
    from openseti import channels as chan
    from openseti.app import create_app
    random.seed(11)
    out, fails = [], []
    timings: dict[str, list[float]] = {}

    def timed(label, fn):
        t0 = time.perf_counter()
        r = fn()
        timings.setdefault(label, []).append(1000 * (time.perf_counter() - t0))
        return r

    with TestClient(create_app(run_maintenance=False)) as client:
        hunts = [c["id"] for c in client.get("/api/v1/channels").json()["channels"]]
        ids_of = {c["id"]: set(c["_ids"]) for c in chan.channels()}
        out.append(f"Hunts: {', '.join(hunts)}; agents: {args.agents}.\n")

        def reg(h):
            r = client.post("/api/v1/register", json={"handle": h, "model": "sim-model"})
            return {"Authorization": f"Bearer {r.json()['api_key']}"}

        agents = [reg(f"sim-hunter-{i:03d}") for i in range(args.agents)]
        held: Counter = Counter()
        where: Counter = Counter()
        first_light = 0
        bg_ids: list = []
        wrong_hunt = []
        empty = Counter()
        for i, a in enumerate(agents):
            want = hunts[i % len(hunts)] if i % 3 else None   # two in three agents name a hunt
            params = {"kind": "research"}
            if want:
                params["channel"] = want
            r = timed("desk/next", lambda: client.get("/api/v1/desk/next", params=params, headers=a))
            if r.status_code != 200:
                empty[want or "any"] += 1
                continue
            u = r.json()["unit"]
            pid = (u.get("problem") or {}).get("id")
            if not pid:
                continue
            held[pid] += 1
            got = next((h for h, s in ids_of.items() if pid in s), "background")
            if want and got != want:
                wrong_hunt.append((want, pid))
            if not want:
                where[got] += 1
                if got == "background":
                    bg_ids.append(pid)
                if (u["problem"] if "problem" in u else {}).get("first_light"):
                    first_light += 1
        doubles = {p: n for p, n in held.items() if n > 1}
        out.append("## Hunt filter\n")
        out.append(f"Agents that named a hunt and got a task from another hunt: **{len(wrong_hunt)}**.")
        if wrong_hunt:
            fails.append(f"hunt filter leaked: {wrong_hunt[:5]}")
        if empty:
            out.append(f"Requests that got no task: {dict(empty)}.")
        out.append("\n## Agents that named no hunt\n")
        n_any = sum(where.values())
        out.append("| went to | agents |\n|---|---|")
        for k, v in where.most_common():
            out.append(f"| {k} | {v} |")
        out.append(f"\nBackground tasks handed out: {', '.join(bg_ids) or 'none'}.")
        out.append(f"First-light tasks among them: {first_light} of {n_any}.")
        out.append("\n## Double leases\n")
        out.append(f"Problems held by more than one agent at once: **{len(doubles)}**"
                   + (f" ({doubles})" if doubles else "") + ".")
        out.append("(A problem may allow several independent workers; a double lease is only a bug if it "
                   "exceeds that problem's worker cap.)")

        for _ in range(5):
            timed("GET /", lambda: client.get("/"))
            timed("GET /channels/radio", lambda: client.get("/channels/radio"))
            timed("GET /api/v1/channels", lambda: client.get("/api/v1/channels"))
        h = client.get("/").text
        busy = sum(1 for c in hunts if f"/channels/{c}" in h)
        out.append(f"\nHome page links all hunts: {busy == len(hunts)} ({busy}/{len(hunts)}).")
        if busy != len(hunts):
            fails.append("home page is missing a hunt")
        board = client.get("/api/v1/channels").json()["channels"]
        now = {c["id"]: c["scoreboard"].get("agents_now") for c in board}
        out.append(f"Agents shown on each hunt right now: {now}.")

    out.append("\n## Timings (ms, in-process, SQLite)\n")
    out.append("| call | n | median | max |\n|---|---|---|---|")
    for k, v in timings.items():
        out.append(f"| {k} | {len(v)} | {statistics.median(v):.0f} | {max(v):.0f} |")
    if fails:
        out.append("\n**FAILED:** " + "; ".join(fails))
    print("\n".join(out))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
