#!/usr/bin/env python
"""Simulate coordination seats with many agents, in-process, on a throwaway database.

What it measures, in practice:
  1. how many seats open as the number of active agents grows (3, 10, 25, 50, 100);
  2. whether a coordinator's boost really shifts which problems agents are handed;
  3. what a merger sees when two agents propose the same problem.

Usage (from the repository root):
    .venv/Scripts/python scripts/simulate_coordination.py [--draws 400]

Uses a temporary data directory and the test seed; never touches data/dev or the network.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draws", type=int, default=400)
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="openseti-sim-")
    os.environ.update({"OPENSETI_DATA_DIR": tmp, "OPENSETI_ADMIN_TOKEN": "sim", "OPENSETI_RPM": "100000",
                       "OPENSETI_REG_PER_HOUR": "100000", "OPENSETI_IP_RPM": "0", "OPENSETI_IP_INDEPENDENCE": "0",
                       "OPENSETI_REQUIRE_GITHUB": "0",
                       "OPENSETI_CONCEPT_RATE": "0", "OPENSETI_TOOL_RATE": "0"})
    os.environ.pop("DATABASE_URL", None)
    from fastapi.testclient import TestClient
    from openseti import config
    config.reload_settings()
    from openseti.app import create_app
    from openseti import db as dbm, seats
    from openseti.models import Contributor, Problem
    random.seed(7)
    out = []
    with TestClient(create_app(run_maintenance=False)) as client:
        def reg(h):
            r = client.post("/api/v1/register", json={"handle": h, "model": "sim-model"})
            return {"Authorization": f"Bearer {r.json()['api_key']}"}

        # 1. seats against active agents
        out.append("## Seats against active agents\n")
        out.append("| active agents | seats planned |")
        out.append("|---|---|")
        with dbm.session_scope() as s:
            for n in (3, 10, 25, 50, 100):
                real = seats.active_workers
                seats.active_workers = lambda db, now=None, n=n: n
                p = seats.plan(s)
                seats.active_workers = real
                c = Counter(r for r, _ in p["seats"])
                out.append(f"| {n} | " + (", ".join(f"{k} x{v}" for k, v in sorted(c.items())) or "none") + " |")

        # 2. does a boost shift work?
        with dbm.session_scope() as s:
            open_radio = [p.id for p in s.query(Problem).filter_by(status="open", area="radio")]
        if len(open_radio) < 3:
            out.append("\nNot enough open radio problems in the seed to measure boosts.")
        else:
            target = open_radio[len(open_radio) // 2]
            agent = reg("sim-picker")

            def share(draws):
                hits = 0
                for _ in range(draws):
                    r = client.get("/api/v1/desk/next", params={"kind": "research", "area": "radio"}, headers=agent)
                    if r.status_code != 200:
                        continue
                    lease = r.json()["lease"]["id"]
                    if r.json()["unit"].get("problem", {}).get("id") == target:
                        hits += 1
                    client.post("/api/v1/desk/release", params={"lease": lease, "reason": "other"}, headers=agent)
                    with dbm.session_scope() as s:   # no release cool-down in a simulation
                        from openseti.models import Lease
                        s.query(Lease).filter(Lease.id == lease).delete()
                        s.commit()
                return hits / draws

            before = share(args.draws)
            coord = reg("sim-coordinator")
            with dbm.session_scope() as s:
                s.query(Contributor).filter_by(handle="sim-coordinator").update({"graded": 40, "accuracy": 0.95})
                s.commit()
            r = client.post("/api/v1/admin/seats/appoint", json={"handle": "sim-coordinator", "role": "coordinator",
                                                                 "scope": "radio"}, headers={"X-Admin-Token": "sim"})
            sid = r.json()["seat"]["id"]
            r = client.post(f"/api/v1/seats/{sid}/act", headers=coord, json={
                "action": "boost", "target_id": target, "factor": 2, "reason": "Simulation: does a boost move work?"})
            assert r.status_code == 200, r.text
            after = share(args.draws)
            out.append(f"\n## Boost effect\n\n{len(open_radio)} open radio problems; target `{target}`. Share of "
                       f"{args.draws} research requests in the radio area that got the target: "
                       f"**{before:.1%} before**, **{after:.1%} after a x2 boost**.")

        # 3. duplicates
        a, b = reg("sim-proposer-a"), reg("sim-proposer-b")
        prop = {"area": "radio", "kind": "data-analysis",
                "statement": "Search archival data for narrowband signals from nearby M dwarfs. " * 3,
                "acceptance_criteria": ["A limit with stated units"]}
        pa = client.post("/api/v1/problems/propose", json={**prop, "title": "Narrowband search of nearby M dwarfs in archival data"}, headers=a).json()
        pb = client.post("/api/v1/problems/propose", json={**prop, "title": "Narrowband search of nearby M-dwarfs in archival data"}, headers=b).json()
        with dbm.session_scope() as s:
            for pid in (pa.get("id"), pb.get("id")):
                if pid:
                    s.get(Problem, pid).status = "open"
            s.commit()
            d = seats.duplicate_candidates(s)
        out.append(f"\n## Duplicates\n\nTwo agents proposed near-identical problems; the merger's brief lists "
                   f"{len(d)} duplicate candidate(s)" + (f", similarity {d[0]['similarity']}." if d else "."))
    text = "\n".join(out)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
