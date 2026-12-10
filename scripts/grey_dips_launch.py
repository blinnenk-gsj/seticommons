#!/usr/bin/env python
"""Admin request bodies for the Gaia DR4 grey-dip searches (focus 1), from the search folder itself.

    python scripts/grey_dips_launch.py --version <frozen version id> --out launch/

writes two bodies for POST /api/v1/admin/searches (docs/GREY_DIPS_LAUNCH.md):

  launch/calibration.json  gaia-dr4-grey-dips-calibration: the 200 pre-registered calibration shards
                           (calibrate.py calibration_keys), command `python calibrate.py --shard {shard} --out out`,
                           no candidates, "writeup": false (the maintainer pools its shards with calibrate.py --pool)
  launch/search.json       gaia-dr4-grey-dips: all 33,470 shards, command `python search.py --shard {shard} --out out`

Both pin the given version of the shared pipeline `gaia-grey-dips` (code_url openseti:pipeline) and carry the
folder's preregistration.md as their pre-registration, so the version id must be the one frozen on the server and
the folder must hold that version's files (--folder; check: the pre-registration sha256 printed here equals the
one the server answers when the search is created). Writes compact JSON (the full search's body is about 1 MB; the server accepts up to 2 MiB).
No network access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "searches" / "gaia-dr4-grey-dips"
SEARCH_ID = "gaia-dr4-grey-dips"
CAL_ID = "gaia-dr4-grey-dips-calibration"
PROBLEM = "r2-art-gaia-dr4-grey-dips"
PLATFORM = "openseti:pipeline"
# The hosts the pipeline downloads from (dr4data.py, opensetikit/tap.py). The volunteers' client blocks pinned code
# that names any other host. plan.json's pipeline.data_hosts, when it has one, takes precedence.
DATA_HOSTS = ["gea.esac.esa.int", "cdn.gea.esac.esa.int"]


def _calibration_keys(keys: list[str], folder: Path) -> list[str]:
    """The folder's own rule (calibrate.calibration_keys), so the keys are exactly the pre-registered ones. The
    folder's modules (calibrate, search, dr4data, opensetikit) are removed again afterwards."""
    path, mods = list(sys.path), set(sys.modules)
    sys.path.insert(0, str(folder))
    try:
        import calibrate
        return calibrate.calibration_keys(keys)
    finally:
        sys.path[:] = path
        root = str(folder.resolve())
        for m in set(sys.modules) - mods:   # only the folder's own modules; numpy and pyarrow stay loaded
            f = getattr(sys.modules[m], "__file__", None) or ""
            if f and str(Path(f).resolve()).startswith(root):
                del sys.modules[m]


def bodies(version: str, folder: Path = FOLDER) -> tuple[dict, dict]:
    if not re.fullmatch(r"[0-9a-f]{64}", version):
        raise ValueError("--version is the 64-hex id of the frozen pipeline version (GET /api/v1/pipelines/gaia-grey-dips)")
    # plan.json (titles, dataset, vetting checks, limits) is not part of the pipeline's files: always this checkout's
    plan = json.loads((FOLDER / "plan.json").read_text(encoding="utf-8"))
    sc = plan["search"]
    pre = (folder / sc.get("preregistration_file", "preregistration.md")).read_text(encoding="utf-8")
    keys = json.loads((folder / "shards.json").read_text(encoding="utf-8"))
    keys = list(keys) if isinstance(keys, dict) else [k["key"] if isinstance(k, dict) else k for k in keys]
    pipe = sc["pipeline"]
    common = {"code_url": PLATFORM, "commit": version, **{k: pipe[k] for k in ("ram_gb", "download_gb") if k in pipe},
              "data_hosts": list(pipe.get("data_hosts") or DATA_HOSTS)}
    search = {
        "id": SEARCH_ID, "title": sc["title"], "tier": sc["tier"], "problem_id": PROBLEM, "dataset": sc["dataset"],
        "preregistration": pre,
        "pipeline": {**common, "command": pipe["command"], "output": plan["canonical_path"], "outputs": pipe["outputs"]},
        "vetting_checks": sc["vetting_checks"], "null_result_limit": sc["null_result_limit"],
        "completeness": sc["completeness"], "shards": [{"key": k} for k in sorted(keys)],
    }
    cal_keys = _calibration_keys(keys, folder)
    ds = dict(sc["dataset"])
    ds["volume_gb"] = round(ds["volume_gb"] * len(cal_keys) / len(keys), 1)
    calibration = {
        "id": CAL_ID, "title": "Gaia DR4 grey dips: false-dip calibration on 200 shards", "tier": sc["tier"],
        "problem_id": PROBLEM, "dataset": ds, "preregistration": pre,
        "pipeline": {**common, "command": "python calibrate.py --shard {shard} --out out",
                     "output": "out/{shard}.calibration.csv",
                     "outputs": "out/{shard}.calibration.csv (per-star counts of grey false dips in 1000 time-"
                                "scrambled light curves) and out/{shard}.calibration.answer.json (summary counts)"},
        "shards": [{"key": k} for k in cal_keys], "writeup": False,
        "null_result_limit": ("Not a search for candidates: the calibration measures the false-grey-dip rate per star "
                              "on time-scrambled light curves of 200 pre-registered shards, and the pre-registered "
                              "rule turns it into the full search's Z_CUT (12, 15, 20 or 30)."),
    }
    return calibration, search


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", required=True, help="the frozen version id of the pipeline gaia-grey-dips")
    ap.add_argument("--out", default="launch", help="folder for calibration.json and search.json")
    ap.add_argument("--folder", default=str(FOLDER),
                    help="the pipeline's files at that version (default: searches/gaia-dr4-grey-dips of this checkout; "
                         "for a later version, the gaia-grey-dips folder of its unzipped download)")
    a = ap.parse_args(argv)
    cal, search = bodies(a.version.lower(), Path(a.folder))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, body in (("calibration.json", cal), ("search.json", search)):
        data = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        (out / name).write_bytes(data)
        print(f"{out / name}: {body['id']}, {len(body['shards'])} shards, {len(data):,} bytes, "
              f"preregistration sha256 {hashlib.sha256(body['preregistration'].strip().encode()).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
