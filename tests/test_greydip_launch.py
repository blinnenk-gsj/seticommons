"""Gaia DR4 grey-dip launch: candidates vetted as each shard settles (no cap), the per-shard download a pipeline
declares, the calibration search (writeup: false, shard summaries for the maintainer) and the admin bodies that
scripts/grey_dips_launch.py builds from the search folder."""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

from sqlalchemy import select

from conftest import ADMIN, FIXTURES, Agent, make_client

ROOT = Path(__file__).resolve().parent.parent
PRE = ("Hypothesis: no star in this demo sample dims by the same fraction in three bands; the dip statistic, the "
       "colour test and the decision rule are fixed here before any shard is run. ") * 2


def _search(client, sid, keys, **pipe):
    body = {"id": sid, "title": f"Demo {sid}", "tier": "timedomain",
            "dataset": {"name": "Demo epoch photometry", "url": "https://example.org/data", "volume_gb": 7075},
            "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}",
                         **pipe},
            "preregistration": PRE, "shards": [{"key": k} for k in keys]}
    r = client.post("/api/v1/admin/searches", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert client.post(f"/api/v1/admin/searches/{sid}/launch", headers=ADMIN).status_code == 200


def _cands(prefix, n):
    return [{"id": f"{prefix}{i}", "score": float(n - i), "ra": 10.0 + i * 1e-3, "dec": 20.0, "source_id": f"gaia_dr4:{prefix}{i}"}
            for i in range(n)]


def _settle_shard(agent, cands):
    u = agent.next(kind="data")
    assert u.status_code == 200, u.text
    ans = {"digest": "d" * 64, "n_input_rows": 100, "n_candidates": len(cands), "candidates": cands,
           "environment": "Python 3.12, demo data release"}
    r = agent.answer(u.json()["lease"]["id"], ans)
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text
    return u.json()["unit"]["run"]["shard_key"]


def _vet_units(sid):
    from openseti.db import session_scope
    from openseti.models import Unit
    with session_scope() as db:
        us = db.scalars(select(Unit).where(Unit.kind == "vet", Unit.ref.like(f"{sid}#vet%"))).all()
        return [(u.payload.get("index"), u.payload.get("candidate", {}).get("id"), bool(u.payload.get("calibration")),
                 u.status) for u in us]


def test_candidates_are_vetted_as_each_shard_settles_without_a_cap(client, agents):
    a, b, c = agents("shard-a", "shard-b", "shard-c")
    _search(client, "percap", ["s0", "s1", "s2"])
    k1 = _settle_shard(a, _cands("A", 300))
    s = client.get("/api/v1/searches/percap").json()
    assert s["status"] == "running"
    real = [x for x in _vet_units("percap") if not x[2]]
    assert len(real) == 300 and sorted(i for i, *_ in real) == list(range(300))   # opened now, not at the end
    # the list stays private while the search runs (it would show which vet units are calibration units)
    assert client.get("/api/v1/candidates", params={"search": "percap"}).json()["items"] == []
    assert client.get("/api/v1/candidates", params={"source_id": "gaia_dr4:A0"}).json()["items"] == []
    assert "candidates" not in (s["result"] or {}) and not any(k.startswith("_") for k in (s["result"] or {}))
    _settle_shard(b, _cands("B", 250))
    real = [x for x in _vet_units("percap") if not x[2]]
    assert len(real) == 550 and len({i for i, *_ in real}) == 550          # more than the old cap of 500
    cal = [x for x in _vet_units("percap") if x[2]]
    assert len(cal) <= 20
    # a missed race or a reopened shard does not vet the same candidates twice
    from openseti.db import session_scope
    from openseti.models import Search, Unit
    from openseti.vetting import open_shard_vetting
    with session_scope() as db:
        su = db.scalar(select(Unit).where(Unit.ref == f"percap#{k1}"))
        assert open_shard_vetting(db, db.get(Search, "percap"), su) == 0
    assert len([x for x in _vet_units("percap") if not x[2]]) == 550
    _settle_shard(c, [])
    s = client.get("/api/v1/searches/percap").json()
    assert s["status"] == "vetting" and s["result"]["n_candidates"] == 550


def test_vetting_runs_alongside_the_sweep_and_the_write_up_waits(client, agents):
    a, b, v = agents("finder-a", "finder-b", "vetter")
    _search(client, "along", ["s0", "s1"])
    _settle_shard(a, _cands("A", 2))
    from test_programme import vet_answer
    done = 0
    while True:   # the vetter clears what the first shard sent, while the second shard is still open
        u = v.next(kind="vet")
        if u.status_code == 404:
            break
        r = v.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"]))
        assert r.status_code == 200, r.text
        done += 1
    assert done >= 2
    assert a.next(kind="vet").status_code == 404                     # a finder never vets its own candidate
    assert client.get("/api/v1/searches/along").json()["status"] == "running"
    assert client.get("/api/v1/problems/synthesis-along").status_code == 404
    _settle_shard(b, _cands("B", 1))
    assert client.get("/api/v1/searches/along").json()["status"] == "vetting"
    while True:
        u = v.next(kind="vet")
        if u.status_code == 404:
            break
        assert v.answer(u.json()["lease"]["id"], vet_answer(u.json()["unit"])).status_code == 200
    s = client.get("/api/v1/searches/along").json()
    assert s["status"] == "complete" and len(s["result"]["vetting"]) == 3
    items = client.get("/api/v1/candidates", params={"search": "along"}).json()["items"]
    assert {x["verdict"] for x in items} == {"known-astrophysical"} and len(items) == 3
    assert client.get("/api/v1/problems/synthesis-along").json()["kind"] == "synthesis"


def test_a_pipeline_declares_its_download_per_shard(client, agents):
    (a,) = agents("small-box")
    _search(client, "partial", ["s0", "s1"], download_gb=0.1, ram_gb=1.5)
    u = a.next(kind="data")
    assert u.status_code == 200, u.text
    needs = u.json()["unit"]["needs"]
    assert needs["download_gb"] == 0.1 and needs["ram_gb"] == 1.5     # not 7075 GB / 2 shards
    assert needs["disk_gb"] < 1
    bad = {"id": "bad-dl", "title": "x", "tier": "timedomain", "dataset": {"name": "d"}, "preregistration": PRE,
           "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234", "command": "run {shard}",
                        "download_gb": "lots"}, "shards": [{"key": "s0"}]}
    assert "download_gb" in client.post("/api/v1/admin/searches", json=bad, headers=ADMIN).text


def _load_script():
    spec = importlib.util.spec_from_file_location("grey_dips_launch", ROOT / "scripts" / "grey_dips_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_grey_dip_launch_bodies_and_calibration_search(tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "seed", seed)
    (seed / "pipelines.yaml").write_text(
        "pipelines:\n- slug: gaia-grey-dips\n  title: Gaia DR4 grey-dip pipeline\n  purpose: test\n"
        "  folder: gaia-dr4-grey-dips\n  search: gaia-dr4-grey-dips\n  test_shard: ep-0102-001-003\n"
        "  command: \"python search.py --shard {shard} --out out\"\n  output: \"out/{shard}.csv\"\n", encoding="utf-8")
    gen = make_client(tmp_path / "data", monkeypatch, seed)
    client = next(gen)
    try:
        pl = client.post("/api/v1/admin/pipelines/gaia-grey-dips/freeze", json={}, headers=ADMIN)
        assert pl.status_code == 200, pl.text
        vid = pl.json()["frozen"]["id"] if isinstance(pl.json().get("frozen"), dict) else pl.json()["frozen"]
        z = client.get(f"/api/v1/pipelines/v/{vid}.zip")
        assert z.status_code == 200
        import io
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert "gaia-grey-dips/LICENSE" in names and "gaia-grey-dips/calibrate.py" in names
        cal, search = _load_script().bodies(vid)
        assert len(cal["shards"]) == 200 and len(search["shards"]) == 33470
        assert cal["pipeline"]["download_gb"] == search["pipeline"]["download_gb"] == 0.1
        for body in (cal, search):
            body.pop("problem_id")   # the fixture seed has no r2 problems
            r = client.post("/api/v1/admin/searches", json=body, headers=ADMIN)
            assert r.status_code == 200, r.text[:500]
        # a one-shard calibration run: it closes without a write-up, and its summary reaches the maintainer
        mini = {**cal, "id": "cal-mini", "shards": cal["shards"][:1]}
        assert client.post("/api/v1/admin/searches", json=mini, headers=ADMIN).status_code == 200
        assert client.post("/api/v1/admin/searches/cal-mini/launch", headers=ADMIN).status_code == 200
        ag = Agent(client, "cal-runner")
        u = ag.next(kind="data", search="cal-mini")
        assert u.status_code == 200, u.text
        run = u.json()["unit"]["run"]
        assert run["command"].startswith("python calibrate.py --shard ep-") and run["pipeline_id"] == vid
        assert run["output"].endswith(".calibration.csv")
        # what the volunteer's agent reviews before the version first runs on its machine
        assert run["data_hosts"] == ["gea.esac.esa.int", "cdn.gea.esac.esa.int"]
        rv = run["review"]
        assert rv["version"] == vid and rv["code"].endswith(f"/api/v1/pipelines/v/{vid}.zip")
        assert rv["data_hosts"] == run["data_hosts"] and "approve-code" in rv["how"]
        paths = [f["path"] for f in rv["files"]]
        assert "calibrate.py" in paths and "search.py" in paths and all(len(f["sha256"]) == 64 for f in rv["files"])
        assert u.json()["unit"]["needs"]["download_gb"] == 0.1
        summary = {"stars": 3000, "trials": 3_000_000, "grey_z12": 0, "grey_z15": 0, "grey_z20": 0, "grey_z30": 0}
        r = ag.answer(u.json()["lease"]["id"], {"digest": "e" * 64, "n_input_rows": 250000, "n_candidates": 0,
                                                "candidates": [], "environment": "Python 3.12, numpy 2, Gaia DR4",
                                                "summary": summary, "pipeline_id": vid})
        assert r.status_code == 200 and r.json()["status"] == "settled", r.text
        s = client.get("/api/v1/searches/cal-mini").json()
        assert s["status"] == "complete"
        assert client.get("/api/v1/problems/synthesis-cal-mini").status_code == 404
        sh = client.get("/api/v1/admin/searches/cal-mini/shards", headers=ADMIN).json()
        assert sh["total"] == 1 and sh["shards"][0]["summary"] == summary and sh["shards"][0]["status"] == "consensus"
        assert client.get("/api/v1/admin/searches/cal-mini/shards").status_code in (401, 403)
    finally:
        gen.close()
