"""The public search kit (openseti/static/kit): canonical digests, sky shards, injection-recovery, plan checks,
and an offline end-to-end run of the example whose answers the server accepts."""
from __future__ import annotations

import copy
import json
import random
import shutil
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent / "openseti" / "static" / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True   # keep __pycache__ out of the served kit folder

from opensetikit import canonical, inject, plan, sky  # noqa: E402


# ------------------------------------------------------------------ canonical output

def test_digest_ignores_row_order_and_sub_rounding_noise(tmp_path):
    rows = [{"id": 30, "x": 1.23456789, "y": "a,b", "ok": True}, {"id": 4, "x": -0.0, "y": None, "ok": False},
            {"id": 100, "x": 2.5e-12, "y": "z", "ok": True}]
    noisy = [{**r, "x": r["x"] * (1 + 1e-12)} for r in reversed(rows)]
    d1 = canonical.write_canonical(tmp_path / "a.csv", rows)
    d2 = canonical.write_canonical(tmp_path / "b.csv", noisy)
    assert d1 == d2 == canonical.digest(tmp_path / "a.csv")
    text = (tmp_path / "a.csv").read_bytes().decode()
    assert text.splitlines()[0] == "id,ok,x,y" and text.splitlines()[1].startswith("4,false,0,")  # numeric id order
    assert "\r" not in text and '"a,b"' in text and "1.23457e+00" in text
    changed = [dict(r) for r in rows]
    changed[0]["x"] = 1.2346
    assert canonical.write_canonical(tmp_path / "c.csv", changed) != d1
    with pytest.raises(ValueError):
        canonical.canonical_bytes([{"id": 1}, {"id": 1}])


def test_float_format_and_candidates(tmp_path):
    assert canonical.fmt_value(float("nan")) == "nan" and canonical.fmt_value(-float("inf")) == "-inf"
    assert canonical.fmt_value(123456.7) == "1.23457e+05" and canonical.fmt_value(7) == "7"
    path = tmp_path / "o.csv"
    canonical.write_canonical(path, [{"id": "b"}, {"id": "a"}])
    assert path.read_text().splitlines() == ["id", "a", "b"]
    c = canonical.candidate(6917528997577384320, 7.123456789, ra=123.456789012345, dec=-45.5, epoch=2016.0,
                            source_id="gaia_dr3:6917528997577384320", g=12.3456789)
    ans = canonical.shard_answer(path, 2, [c], "Gaia DR3 test release")
    got = ans["candidates"][0]
    assert got["id"] == "6917528997577384320" and got["score"] == 7.12346 and got["ra"] == 123.456789
    assert got["source_id"].startswith("gaia_dr3:") and got["epoch"] == 2016.0 and got["g"] == 12.3457
    assert "Python" in ans["environment"] and "Gaia DR3 test release" in ans["environment"]
    assert plan.check_shard(ans) == []


# ------------------------------------------------------------------ sky shards

def test_sky_shards_tile_the_source_id_range():
    assert sky.GAIA_L12_DIVISOR == 34359738368
    for level in (0, 1, 2):
        shards = sky.shards_for_level(level)
        assert len(shards) == 12 * 4 ** level and sky.check_tiling(shards) == []
        assert shards[0]["spec"]["source_id_min"] == 0
        assert shards[-1]["spec"]["source_id_max"] == 12 * 4 ** 12 * 2 ** 35 - 1
        for a, b in zip(shards, shards[1:]):
            assert b["spec"]["source_id_min"] == a["spec"]["source_id_max"] + 1
    assert sky.check_tiling(sky.shards_for_level(1)[:-1])   # a missing pixel is reported
    spec = sky.parse_key("hpx5-4000")
    assert spec == sky.spec_for(5, 4000) and sky.parse_key("other") is None
    assert sky.adql_where(spec) == f"source_id BETWEEN {spec['source_id_min']} AND {spec['source_id_max']}"
    # a level-12 pixel id inside the level-5 pixel maps back to it
    sid = 4000 * 4 ** 7 * 2 ** 35 + 12345
    assert sky.pixel_of(sid, 5) == 4000 and sky.pixel_of(sid, 12) == 4000 * 4 ** 7
    assert len({s["key"] for s in sky.shards_for_level(6)}) == 49152 <= sky.SERVER_MAX_SHARDS


# ------------------------------------------------------------------ injection-recovery

def test_injection_recovery_is_monotonic_and_reports_thresholds():
    rng = random.Random(3)
    rows = [{"id": i, "v": rng.gauss(0, 1)} for i in range(400)]

    def detector(rs):
        return {r["id"] for r in rs if r["v"] > 3.5}

    def injector(row, amp, rng):
        row["v"] += amp
        return row

    amps = [0.0, 0.5, 1, 2, 3, 4, 5, 6, 8]
    res = inject.recovery_curve(rows, injector, detector, amps, n_per_amplitude=200, seed=7)
    fr = [r["fraction"] for r in res]
    assert fr == sorted(fr) and fr[0] < 0.05 and fr[-1] == 1.0
    assert all(r["lo95"] <= r["fraction"] <= r["hi95"] for r in res)
    assert res == inject.recovery_curve(rows, injector, detector, amps, n_per_amplitude=200, seed=7)
    a50, a90 = inject.amplitude_at(res, 0.5), inject.amplitude_at(res, 0.9)
    assert 2.5 < a50 < 4.5 and a50 < a90 < 6
    lo, hi = inject.wilson(0, 10)
    assert lo == 0 and 0.25 < hi < 0.35
    s = inject.completeness_sentence(res, what="a step added to v", unit="sigma", detection_rule="v > 3.5")
    assert 40 <= len(s) <= 1500 and "50% recovery at" in s and "200 injections" in s


# ------------------------------------------------------------------ plan checks

def _good_plan() -> dict:
    return {
        "kind": "search-plan", "title": "A valid example search plan", "summary": "S" * 60, "body": "B" * 300,
        "code_url": "https://github.com/example/search", "commit": "abc1234def",
        "outputs": [{"name": "test_shard_digest", "value": "c" * 64, "tolerance": 0}], "references": [],
        "search": {"title": "Example search", "tier": "catalog",
                   "dataset": {"name": "Gaia DR3", "url": "https://gea.esac.esa.int/archive/", "version": "DR3"},
                   "preregistration": "P" * 220,
                   "pipeline": {"code_url": "https://github.com/example/search", "commit": "ABC1234DEF",
                                "command": "python run.py {shard}"},
                   "shards": [{"key": "a", "spec": 1}, {"key": "b", "spec": 2}], "test_shard": "b",
                   "vetting_checks": ["one: first check", "two: second check"],
                   "null_result_limit": "N" * 50, "completeness": "C" * 50}}


BREAKS = {
    "kind": lambda a: a.update(kind="result"),
    "title": lambda a: a.update(title="short"),
    "summary": lambda a: a.update(summary="too short"),
    "body": lambda a: a.update(body="x" * 100),
    "code_url must be an https": lambda a: a.update(code_url="http://github.com/example/search"),
    "commit": lambda a: a.update(commit="not-a-sha"),
    "data_urls": lambda a: a.update(data_urls=["ftp://x"]),
    "tolerance": lambda a: a["outputs"].append({"name": "n", "value": 1, "tolerance": -1}),
    "test_shard_digest": lambda a: a.update(outputs=[{"name": "other", "value": 1}]),
    "64-hex": lambda a: a["outputs"][0].update(value="xyz"),
    "search.title": lambda a: a["search"].update(title="--"),
    "search.tier": lambda a: a["search"].update(tier="huge"),
    "preregistration": lambda a: a["search"].update(preregistration="too short"),
    "pipeline needs": lambda a: a["search"]["pipeline"].pop("commit"),
    "{shard} placeholder": lambda a: a["search"]["pipeline"].update(command="python run.py"),
    "must equal": lambda a: a["search"]["pipeline"].update(code_url="https://github.com/other/repo"),
    "1-50000": lambda a: a["search"].update(shards=[]),
    "needs a key": lambda a: a["search"]["shards"].append({"spec": 3}),
    "unique": lambda a: a["search"]["shards"].append({"key": "a"}),
    "shell command": lambda a: a["search"]["shards"].append({"key": "x;rm"}),
    "vetting_checks": lambda a: a["search"].update(vetting_checks=["a: x", "a: y"]),
    "null_result_limit": lambda a: a["search"].update(null_result_limit="short"),
    "completeness": lambda a: a["search"].update(completeness="c" * 1600),
    "test_shard must": lambda a: a["search"].update(test_shard="zzz"),
    "dataset": lambda a: a["search"].update(dataset={"name": "x"}),
}


def test_plan_check_catches_each_rule_and_reports_all():
    assert plan.check(_good_plan()) == []
    for needle, brk in BREAKS.items():
        a = copy.deepcopy(_good_plan())
        brk(a)
        errs = plan.check(a)
        assert any(needle in e for e in errs), (needle, errs)
    a = copy.deepcopy(_good_plan())
    for brk in (BREAKS["title"], BREAKS["search.tier"], BREAKS["completeness"]):
        brk(a)
    assert len(plan.check(a)) == 3                  # every error at once, not only the first
    assert plan.check({"kind": "search-plan"})      # missing search object does not crash
    assert plan.check_shard({"digest": "x", "n_input_rows": -1, "candidates": [{}], "environment": "x"}) and \
        len(plan.check_shard({})) == 4


def test_unsafe_shard_keys_are_refused():
    with pytest.raises(ValueError):
        plan._command("run {shard}", "a&&b")
    assert plan._command("tool --shard {shard}", "hpx5-1") == "tool --shard hpx5-1"


# ------------------------------------------------------------------ end to end on the synthetic fixture

def _offline_kit(tmp_path) -> Path:
    work = tmp_path / "kit"
    shutil.copytree(KIT, work, ignore=shutil.ignore_patterns("__pycache__", "out", "shards.json"))
    cfg = json.loads((work / "example" / "plan.json").read_text(encoding="utf-8"))
    cfg["search"]["pipeline"]["commit"] = "0123456789abcdef0123456789abcdef01234567"
    cfg["run_command"] = "python example/search.py --shard {shard} --input example/synthetic_shard.csv --out out"
    (work / "example" / "plan_offline.json").write_text(json.dumps(cfg), encoding="utf-8")
    return work


def test_example_end_to_end_is_accepted_by_the_server(tmp_path, client, agents):
    from conftest import ADMIN  # noqa: F401  (the client fixture sets up the app and database)
    from openseti.programme import validate_shard

    work = _offline_kit(tmp_path)
    answer, errors, warnings = plan.build(work / "example" / "plan_offline.json", workdir=work)
    assert errors == [] and any("run_command" in w for w in warnings)
    assert len(answer["search"]["shards"]) == 12288 and answer["search"]["test_shard"] == "hpx5-4000"
    shard = json.loads((work / "out" / "hpx5-4000.answer.json").read_text(encoding="utf-8"))
    assert shard["digest"] == canonical.digest(work / "out" / "hpx5-4000.csv") == answer["outputs"][0]["value"]
    assert validate_shard(shard)["n_candidates"] == 4 and shard["n_input_rows"] == 900
    assert {c["id"] for c in shard["candidates"]} == {"2251847664431289134", "2251956501422284455",
                                                      "2252060647163667291", "2252164792905049812"}
    c0 = shard["candidates"][0]
    assert c0["source_id"] == f"gaia_dr4:{c0['id']}" and c0["epoch"] == 2017.5 and -90 <= c0["dec"] <= 90
    # a second run reproduces the digest byte for byte
    again = plan.run_shard(plan.load_config(work / "example" / "plan_offline.json"), "hpx5-4000", work)
    assert again["digest"] == shard["digest"]

    (author,) = agents("kit-planner")
    r = author.next(problem="radio-test-problem", model="test-model")
    assert r.status_code == 200, r.text
    res = author.answer(r.json()["lease"]["id"], answer)
    assert res.status_code == 200, res.text

    from openseti import db as dbm
    from openseti.models import Contribution
    with dbm.session_scope() as db:
        meta = db.get(Contribution, res.json()["contribution"]["id"]).meta
        assert meta["search"]["test_shard"] == "hpx5-4000" and len(meta["search"]["shards"]) == 12288
        assert meta["search"]["pipeline"]["vetting_checks"][0].startswith("data-quality:")


def test_example_completeness_on_fixture():
    sys.path.insert(0, str(KIT / "example"))
    import completeness
    res = completeness.run("hpx5-4000", str(KIT / "example" / "synthetic_shard.csv"), n=40)
    fr = [r["fraction"] for r in res]
    assert fr == sorted(fr) and fr[-1] > 0.8
    assert 40 <= len(completeness.sentence(res)) <= 1500
