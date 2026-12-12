"""Replay public GETs against an isolated, seeded SQLite database. No external traffic."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tracemalloc

import httpx
from sqlalchemy import event, select


async def run(root, scratch, repeats, memory):
    sys.path.insert(0, str(root))
    os.environ.update(DATABASE_URL="", OPENSETI_DATA_DIR=scratch, OPENSETI_SEED_DIR=str(root / "seed"),
                      OPENSETI_RESOLVER="0", OPENSETI_GZIP="0", OPENSETI_IP_RPM="0",
                      OPENSETI_BASE_URL="https://seticommons.org")
    from openseti import db, targets
    from openseti.app import create_app
    from openseti.models import Paper, Problem

    logging.basicConfig(level=logging.WARNING)
    app = create_app(seed=True, run_maintenance=False)
    with db.session_scope() as session:
        papers = session.scalars(select(Paper.id).where(Paper.status == "verified").order_by(Paper.id).limit(40)).all()
        problems = session.scalars(select(Problem.id).where(Problem.status == "open").order_by(Problem.id).limit(40)).all()
    stars = sorted(targets.stars())[:40]
    count = 0

    @event.listens_for(db.engine(), "before_cursor_execute")
    def query(*args):
        nonlocal count
        count += 1

    cases = {
        "health": ["/healthz"], "join": ["/join"], "invite": ["/join?problem=" + p for p in problems],
        "home": ["/"], "desk": ["/desk"], "channel": ["/channels/radio"], "papers": ["/papers/" + p for p in papers],
        "questions": ["/problems/" + p for p in problems],
        "agent": ["/api/v1/problems/" + p for p in problems],
        "stars": ["/stars/" + p for p in stars], "activity": ["/fragments/activity"],
        "graph": ["/api/v1/graph?compact=true"], "export": ["/api/v1/export/all.json"],
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://seticommons.org") as c:
        for name, urls in cases.items():
            t = time.perf_counter()
            first = await c.get(urls[-1])
            cold = (time.perf_counter() - t) * 1000
            first.raise_for_status()
            times, cpu, queries, sizes = [], [], [], []
            for i in range(repeats if name != "export" else min(3, repeats)):
                before, t, cp = count, time.perf_counter(), time.process_time()
                r = await c.get(urls[i % len(urls)])
                cpu.append((time.process_time() - cp) * 1000)
                times.append((time.perf_counter() - t) * 1000)
                queries.append(count - before)
                r.raise_for_status()
                sizes.append(len(r.content))
            peak = None
            if memory:
                tracemalloc.start()
                measured = await c.get(urls[0])
                if name == "export":
                    r = measured
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
            etag = r.headers.get("etag")
            rechecks = []
            for _ in range(10 if etag else 0):
                t = time.perf_counter()
                conditional = await c.get(str(r.url), headers={"If-None-Match": etag})
                rechecks.append((time.perf_counter() - t) * 1000)
            if not etag:
                conditional = r
            digest = None
            if name in ("graph", "export"):
                obj = r.json()
                obj.pop("exported_at", None)
                digest = hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()
            print(json.dumps(dict(case=name, n=len(times), first_ms=round(cold, 2),
                 median_ms=round(statistics.median(times), 3), cpu_ms=round(statistics.mean(cpu), 3),
                 sql=statistics.median(queries), bytes=statistics.median(sizes), peak_bytes=peak,
                 repeat_ms=round(statistics.median(rechecks or times), 3),
                 repeat_status=conditional.status_code, repeat_bytes=len(conditional.content), sha256=digest)), flush=True)
    db.engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--memory", action="store_true", help="Extra request with Python allocation tracing")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(run(args.root.resolve(), folder, max(1, args.repeats), args.memory))
