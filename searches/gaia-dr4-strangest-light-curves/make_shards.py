"""Write shards.json (shard key -> spec) and put the shard list into plan.json.

The bulk VariUnsupervised folder lists every file with its size and MD5 (_data_file_sizes.txt, _MD5SUM.txt). Files
are packed in source_id order into shards of about TARGET_MB (never above MAX_MB, never across a HEALPix level-0
pixel); see vudata.make_shards. The spec of a shard lists its regions and their MD5 sums, so the pipeline needs no
listing at run time and checks every byte it downloads.

    python make_shards.py            # live listing from the CDN
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vudata   # noqa: E402

TARGET_MB, MAX_MB = 80, 150


def main() -> int:
    files = vudata.list_files()
    if any(f["md5"] is None for f in files):
        raise RuntimeError("a bulk file has no MD5 in _MD5SUM.txt")
    shards = vudata.make_shards(files, TARGET_MB, MAX_MB)
    (HERE / "shards.json").write_text(json.dumps({s["key"]: s["spec"] for s in shards}, separators=(",", ":")) + "\n",
                                      encoding="utf-8", newline="\n")
    plan_p = HERE / "plan.json"
    if plan_p.exists():
        plan = json.loads(plan_p.read_text(encoding="utf-8"))
        # list form, so that the kit's `plan build` rewrites the same shards.json (key -> spec)
        plan["search"]["shards"] = [{"key": s["key"], "spec": s["spec"], "size_mb": s["size_mb"]} for s in shards]
        plan_p.write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8", newline="\n")
    mb = [s["size_mb"] for s in shards]
    print(f"{len(files)} files, {sum(f['bytes'] for f in files) / 1e9:.2f} GB -> {len(shards)} shards "
          f"({min(mb)}-{max(mb)} MB, median {sorted(mb)[len(mb) // 2]} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
