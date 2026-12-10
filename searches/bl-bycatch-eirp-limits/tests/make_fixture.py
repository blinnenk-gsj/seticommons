"""Cut the offline test fixture out of the saved inputs of the test shard (cache/t60.inputs.json.gz).

    python tests/make_fixture.py            # writes tests/fixtures/fx.inputs.json.gz and fx.digest

The fixture keeps a few names of t60 (GBT L, S, C, X and a Parkes 10-cm target, a published cadence with a published
event and an OFF position), their file records, the headers of their high-resolution files and the Gaia DR4 cones
their pointings need. Real data fetched on 2026-12-09 (Gaia: CC BY-NC 3.0 IGO).
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import search   # noqa: E402

NAMES = ["HIP7078", "HIP25220_OFF", "HIP66308", "HIP82860", "HIP98906", "HIP111960_R"]


def main() -> int:
    full = search.load_inputs(ROOT / "cache", "t60")
    names = [n for n in full["names"] if n in NAMES]
    records = {n: full["records"][n] for n in names}
    urls = set(search.header_files(records))
    headers = {u: h for u, h in full["headers"].items() if u in urls}
    cones = {k: full["cones"][k] for k in search.cone_plan(search.build_pointings(records, headers))}
    fx = {"names": names, "records": records, "headers": headers, "cones": cones}
    p = search.save_inputs(HERE / "fixtures", "fx", fx)
    out = HERE / "fixtures" / "_out"
    search.main(["--shard", "fx", "--input", str(HERE / "fixtures"), "--out", str(out)])
    from opensetikit import canonical
    (HERE / "fixtures" / "fx.digest").write_text(canonical.digest(out / "fx.csv") + "\n", encoding="utf-8")
    for f in out.iterdir():
        f.unlink()
    out.rmdir()
    print(f"{p}: {p.stat().st_size} bytes, {len(names)} names, {len(headers)} headers, {len(cones)} cones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
