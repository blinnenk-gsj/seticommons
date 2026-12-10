"""The focus queue in the real seed: eleven focuses in launch order, each with its campaign, shared pipeline,
pipeline question and issues, search ids that match what the search's plan creates, machine needs copied from
the plan, and pinned files the client's safety scan lets run."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "seed"
LAUNCH_ORDER = ["gaia-grey-dips", "infrared-waste-heat", "gaia-strangest-light-curves", "solar-lens-relays",
                "gaia-planets-lasers", "bl-bycatch", "gaia-beacons", "ztf-grey-dips", "bl-high-drift",
                "bl-negative-dm", "alert-stream-flashes"]
CALIBRATION_FIRST = {"ztf-grey-dips", "gaia-beacons", "bl-high-drift", "bl-negative-dm", "gaia-strangest-light-curves"}


def _yaml(name: str) -> dict:
    return yaml.safe_load((SEED / name).read_text(encoding="utf-8")) or {}


FOCUS = _yaml("focus.yaml")
PIPES = {p["slug"]: p for p in _yaml("pipelines.yaml")["pipelines"]}
CAMPS = {c["id"]: c for c in _yaml("campaigns.yaml")["campaigns"]}


def _plan(folder: str, name: str = "plan.json") -> dict:
    return json.loads((ROOT / "searches" / folder / name).read_text(encoding="utf-8"))["search"]


def _pipe_of(f: dict) -> dict:
    slug = next(p["pipeline"] for p in f["phases"] if p.get("pipeline"))
    return PIPES[slug]


def test_queue_is_numbered_in_launch_order_with_plain_summaries():
    fs = FOCUS["focuses"]
    assert FOCUS["current"] == "gaia-grey-dips"
    assert [f["id"] for f in sorted(fs, key=lambda f: f["number"])] == LAUNCH_ORDER
    assert [f["number"] for f in sorted(fs, key=lambda f: f["number"])] == list(range(1, 12))
    for f in fs:
        s = f.get("summary") or ""
        assert 40 < len(s) <= 240 and s.endswith(".") and s.count(". ") == 0, (f["id"], s)
        assert f["campaign"] in CAMPS, f["id"]
        phase_ids = [p["id"] for p in f["phases"]]
        assert phase_ids[0] == "pipeline", f["id"]
        if f["id"] in CALIBRATION_FIRST:
            assert phase_ids.index("calibration") < phase_ids.index("sweep"), f["id"]


def test_search_ids_match_what_the_plans_create():
    from openseti.text import slugify
    for f in FOCUS["focuses"][1:]:
        pl = _pipe_of(f)
        spec = _plan(pl["folder"])
        sid = slugify(str(spec.get("id") or spec.get("title")), 80)
        assert f["search"] == pl["search"] == CAMPS[f["campaign"]]["search"] == sid, f["id"]
        sweeps = {p["search"] for p in f["phases"] if p.get("search") and p["id"] != "calibration"}
        assert sweeps == {sid}, f["id"]
        cal = next((p for p in f["phases"] if p["id"] == "calibration" and p.get("search")), None)
        if cal:
            assert cal["search"] == sid + "-calibration", f["id"]
    beacons = _plan("gaia-dr4-beacons", "plan_calibration.json")
    assert beacons["id"] == "gaia-dr4-beacons-calibration"


def test_pipelines_record_the_plan_machine_needs_and_have_open_issues():
    problems = {p["id"]: p for p in FOCUS["problems"]}
    for slug, pl in PIPES.items():
        if not pl.get("folder"):
            continue
        need = _plan(pl["folder"])["pipeline"]
        for k in ("data_hosts", "ram_gb", "download_gb"):
            assert pl.get(k) == need.get(k), (slug, k, pl.get(k), need.get(k))
        assert pl["data_hosts"], slug
        assert pl["problem"] in problems, slug
        assert pl["issues"] and all(i in problems for i in pl["issues"]), slug


def test_seed_text_does_not_send_shards_to_a_sandbox_flag():
    texts = [x for f in FOCUS["focuses"] for x in f.get("how_agents_help") or []]
    texts += [str(p.get("statement")) for p in FOCUS["problems"]]
    for t in texts:
        assert "--allow-network" not in t and "Docker" not in t and "sandbox" not in t, t[:120]


def test_pinned_version_one_passes_the_client_scan(tmp_path):
    sys.path.insert(0, str(ROOT / "openseti" / "static"))
    import seticommons as sc
    from openseti.pipelines import DEFAULT_INCLUDE
    for slug, pl in PIPES.items():
        if not pl.get("folder"):
            continue
        src, dst = ROOT / "searches" / pl["folder"], tmp_path / slug
        for g in pl.get("include") or DEFAULT_INCLUDE:
            for x in sorted(src.glob(g)):
                if x.is_file() and "__pycache__" not in x.parts:
                    (dst / x.relative_to(src)).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(x, dst / x.relative_to(src))
        rep = sc.scan_code(dst, pl["command"].replace("{shard}", pl["test_shard"]), pl["data_hosts"])
        first = sc.format_scan(rep).splitlines()[0]
        assert " 0 block" in first, (slug, sc.format_scan(rep))
        shutil.rmtree(dst)


@pytest.mark.parametrize("folder", ["gaia-dr4-beacons", "gaia-dr4-strangest-light-curves", "gaia-planets-lasers",
                                    "bl-bycatch-eirp-limits"])
def test_shard_specs_come_from_the_pinned_table(folder):
    text = (ROOT / "searches" / folder / "search.py").read_text(encoding="utf-8")
    assert "OPENSETI_SHARDS" not in text and "opensetikit.plan" not in text and "import ctypes" not in text
