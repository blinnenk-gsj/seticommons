"""Write shards.json and the shard list of plan.json from the frozen BL target list.

Shard t60 (the test shard) is the 60 names drawn with random.seed(20261207); random.sample(names, 60) from the
list-targets output with the empty name removed (data/bl_targets_2026-12-09.json, 12,087 entries with the empty
one). Every other name goes into shards n001, n002, ... of at most NAMES_PER_SHARD (50) names, in order of
(base name, name), so that a target and its _OFF/_R/_S/_B<n> variants usually share a shard. Every name is in
exactly one shard.

    python make_shards.py            # writes shards.json and updates plan.json's search.shards
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from search import base_name   # noqa: E402

TARGETS = HERE / "data" / "bl_targets_2026-12-09.json"
NAMES_PER_SHARD = 50
TEST_SEED, TEST_N = 20261207, 60


def make() -> dict:
    names = [n for n in json.loads(TARGETS.read_text(encoding="utf-8")) if n]
    random.seed(TEST_SEED)
    test = random.sample(names, TEST_N)
    rest = sorted(set(names) - set(test), key=lambda n: (base_name(n), n))
    shards = {"t60": {"names": test}}
    for i in range(0, len(rest), NAMES_PER_SHARD):
        shards[f"n{i // NAMES_PER_SHARD + 1:03d}"] = {"names": rest[i:i + NAMES_PER_SHARD]}
    assert sum(len(s["names"]) for s in shards.values()) == len(names) == len(set(names))
    return shards


def main() -> int:
    shards = make()
    (HERE / "shards.json").write_text(json.dumps(shards, separators=(",", ":")) + "\n", encoding="utf-8")
    p = HERE / "plan.json"
    if p.exists():
        cfg = json.loads(p.read_text(encoding="utf-8"))
        cfg["search"]["shards"] = [{"key": k, "spec": v} for k, v in shards.items()]
        p.write_text(json.dumps(cfg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(shards)} shards, {sum(len(s['names']) for s in shards.values())} names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
