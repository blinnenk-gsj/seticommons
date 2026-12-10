"""Write the shard list (plan.json's shards) from the CDN's file list of the Golden-sample per-CCD product.

Each shard is one bulk file; its spec names the next file of the same region ("next"), whose smallest source_id
closes this shard's interval of short-timescale rows (null for the last file of a region). size_mb is the
expected download: the file size times DOWNLOAD_FRACTION, measured on the test shard.

    python make_shards.py   # writes shard_list.json, calibration_shards.json and the shards of plan.json and
                            # plan_calibration.json
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dr4data   # noqa: E402

DOWNLOAD_FRACTION = 0.277  # bytes read / file bytes on cc-0102-001-003: 71955283 / 259768162 (see README)


def main():
    files = dr4data.list_bulk_files()
    keys = [(dr4data.shard_key(p), size) for p, size in files]
    keys.sort(key=lambda x: x[0])
    out = []
    for i, (k, size) in enumerate(keys):
        r = dr4data.parse_key(k)["region"]
        nxt = keys[i + 1][0] if i + 1 < len(keys) and dr4data.parse_key(keys[i + 1][0])["region"] == r else None
        out.append({"key": k, "spec": {"next": nxt, "file_bytes": size},
                    "size_mb": round(size * DOWNLOAD_FRACTION / 1e6, 1)})
    Path(HERE / "shard_list.json").write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(out)} shards, {sum(s for _, s in keys) / 1e12:.3f} TB in files, "
          f"{sum(o['size_mb'] for o in out) / 1e6:.3f} TB expected download")
    cal = [out[i] for i in range(0, 26 * 200, 26)]          # calibration shards (preregistration.md)
    Path(HERE / "calibration_shards.json").write_text(json.dumps([c["key"] for c in cal], indent=0) + "\n",
                                                      encoding="utf-8")
    for name in ("plan.json", "plan_calibration.json"):     # put the shard lists into the plan configs
        pth = HERE / name
        if pth.exists():
            cfg = json.loads(pth.read_text(encoding="utf-8"))
            cfg["search"]["shards"] = out if name == "plan.json" else cal
            pth.write_text(json.dumps(cfg, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
