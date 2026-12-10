"""scripts/check_seed.py: references the seeding resolves (seed YAML or corpus) are not warned about; real gaps are."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from conftest import FIXTURES

ROOT = Path(__file__).resolve().parent.parent


def _check(seed: Path) -> list[str]:
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_seed.py"), "--dir", str(seed)],
                         capture_output=True, text=True, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)})
    return out.stdout.splitlines()


def test_corpus_references_pass_and_duplicates_are_sorted_by_what_they_lose(tmp_path):
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed", seed)
    f = seed / "test.yaml"
    d = yaml.safe_load(f.read_text(encoding="utf-8"))
    alpha = next(p for p in d["papers"] if p["id"] == "alpha2017search")
    d["problems"][0]["references"] = ["alpha2017search", "oldie1960interstellar", "nosuch2099paper"]
    f.write_text(yaml.safe_dump(d), encoding="utf-8")
    # a copy listing the same paper again with fewer fields and extra areas, and one whose summary differs
    same = {"id": "alpha2017search", "title": alpha["title"], "doi": alpha["doi"], "areas": ["radio", "methods"],
            "kind": alpha["kind"], "year": alpha["year"]}
    other = {**same, "summary": "A different summary."}
    (seed / "zz_dups.yaml").write_text(yaml.safe_dump({"papers": [same, other]}), encoding="utf-8")
    lines = _check(seed)
    warns = [x for x in lines if x.startswith("WARN")]
    assert not any("oldie1960interstellar" in x for x in warns), warns     # a corpus paper resolves
    assert any("reference nosuch2099paper not in seed or corpus" in x for x in warns), warns
    assert any(x.startswith("INFO  1 paper(s)") for x in lines), lines
    dup = [x for x in warns if "duplicate id" in x]
    assert len(dup) == 1 and "summary is dropped" in dup[0], dup
