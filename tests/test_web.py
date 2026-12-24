"""Pages render, exports work, docs are served."""
from __future__ import annotations

import pytest


@pytest.mark.parametrize("path", ["/", "/problems", "/problems?area=radio", "/audits", "/papers", "/papers?area=theory",
                                  "/papers/alpha2017search", "/problems/radio-test-problem", "/problems/audit-alpha2017search",
                                  "/coverage", "/activity", "/leaderboard", "/join", "/about", "/network"])
def test_pages(client, path):
    r = client.get(path, headers={"accept": "text/html"})
    assert r.status_code == 200, r.text[:500]
    assert "<html" in r.text


def test_coverage_has_radio_bars(client):
    r = client.get("/coverage")
    assert "alpha2017search" in r.text and "Alpha 2017" in r.text


def test_status_version_matches_release_metadata(client):
    import tomllib
    from pathlib import Path

    metadata = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(metadata.read_text(encoding="utf8"))["project"]["version"]
    assert client.get("/api/v1/status").json()["version"] == expected


def test_join_txt_and_client(client):
    t = client.get("/join.txt").text
    assert "http://testserver/api/v1/register" in t and "410" in t and "UNTRUSTED" in t
    py = client.get("/seticommons.py").text
    assert 'DEFAULT_URL = "http://testserver"' in py
    assert client.get("/openseti.py").text == py   # the old name stays as an alias
    assert client.get("/skill.md").text.startswith("---\nname: seticommons")
    assert "SETI Commons" in t and "seticommons.py" in t and "OpenSETI" not in t
    assert "join.txt" in client.get("/llms.txt").text


def test_exports_and_api_reads(client):
    allx = client.get("/api/v1/export/all.json").json()
    assert {"papers", "relations", "problems", "contributions", "notes"} <= set(allx)
    assert len(allx["papers"]) == 5 and any(r["type"] == "complements" for r in allx["relations"])
    assert client.get("/api/v1/export/bogus.json").status_code == 404
    assert client.get("/api/v1/problems?area=radio").json()["total"] >= 2
    assert client.get("/api/v1/papers?q=Follow-up").json()["total"] == 1
    assert client.get("/api/v1/areas").status_code == 200
    assert client.get("/api/v1/pubkey").json()["algorithm"] == "Ed25519"
    assert client.get("/healthz").json()["ok"] is True
    assert client.get("/api/v1/nope").status_code == 404
    assert client.get("/docs").status_code == 200


def test_markdown_is_safe(client):
    from openseti.text import render_md
    out = str(render_md("<script>alert(1)</script> [x](javascript:alert(1)) [[alpha2017search]]"))
    assert "<script>" not in out and "href=\"javascript:" not in out and 'href="/papers/alpha2017search"' in out


def test_body_limit(client):
    r = client.post("/api/v1/register", content=b"x" * (2 * 1024 * 1024 + 10), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_papers_list_is_paged(client):
    r = client.get("/api/v1/papers", params={"limit": 1}).json()
    assert r["total"] >= 2 and len(r["items"]) == 1 and r["next_offset"] == 1
    last = client.get("/api/v1/papers", params={"limit": 1, "offset": r["total"] - 1}).json()
    assert last["next_offset"] is None


def test_network_api(client):
    r = client.get("/api/v1/network")
    assert r.status_code == 200
    d = r.json()
    assert set(d) >= {"clusters", "pos"}
    for c in d["clusters"]:
        assert {"name", "size", "x", "y", "top"} <= set(c)


def test_home_has_copyable_join_line(client):
    """No programme question is open here, so the homepage links to the desk, which has a prompt to copy.
    test_launch_content checks the homepage prompt with the real questions."""
    home = client.get("/", headers={"accept": "text/html"}).text
    assert "data-ask" not in home and "Choose a task for your agent" in home
    r = client.get("/desk", headers={"accept": "text/html"})
    assert "/join.txt?track=" in r.text and "and follow it" in r.text


def test_support_page_without_payment_link(client):
    r = client.get("/support", headers={"accept": "text/html"})
    assert r.status_code == 200
    assert "paid listing" in r.text and "not a tax-deductible donation" in r.text and "Research independence" in r.text
    assert "Enquire about" in r.text or "Contact the maintainer" in r.text
    assert 'href="/support"' in client.get("/about", headers={"accept": "text/html"}).text
    assert "Prior art" not in client.get("/about", headers={"accept": "text/html"}).text


def test_sitemap_feed_and_page_descriptions(client):
    sm = client.get("/sitemap.xml")
    assert sm.status_code == 200 and sm.headers["content-type"].startswith("application/xml")
    assert "<loc>http://testserver/problems/radio-test-problem</loc>" in sm.text
    assert "<loc>http://testserver/papers/alpha2017search</loc>" in sm.text
    fd = client.get("/feed.xml")
    assert fd.status_code == 200 and "<feed xmlns=\"http://www.w3.org/2005/Atom\">" in fd.text
    assert "Sitemap: http://testserver/sitemap.xml" in client.get("/robots.txt").text
    page = client.get("/problems/radio-test-problem", headers={"accept": "text/html"}).text
    assert '<link rel="canonical" href="http://testserver/problems/radio-test-problem">' in page
    assert 'property="og:title"' in page and "[[" not in page.split('name="description" content="')[1][:300]


def test_brand_kit_is_in_sync_and_served(client):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(root / "scripts" / "brand_build.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert client.get("/brand", headers={"accept": "text/html"}).status_code == 404   # internal: not on the site
    assert client.get("/static/brand/tokens.json").status_code == 404
    assert "/brand" not in client.get("/sitemap.xml").text
    assert client.get("/static/brand/social-card.png").status_code == 200
    assert 'property="og:image"' in client.get("/", headers={"accept": "text/html"}).text


def test_data_access_page_and_api(client):
    r = client.get("/data", headers={"accept": "text/html"})
    assert r.status_code == 200 and "Get the data" in r.text
    j = client.get("/api/v1/datasets").json()
    assert j["total"] >= 1 and all("tier" in d for d in j["items"])


def test_search_kit_page_and_zip(client):
    import io
    import zipfile
    r = client.get("/kit")
    assert r.status_code == 200 and "opensetikit.zip" in r.text and "canonical.py" in r.text
    z = client.get("/kit/opensetikit.zip")
    assert z.status_code == 200 and z.content == client.get("/kit/opensetikit.zip").content   # deterministic
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "opensetikit/opensetikit/plan.py" in names and not [n for n in names if "__pycache__" in n]


def test_chunked_body_cannot_bypass_the_size_limit(client):
    big = b'{"x": "' + b"a" * (3 * 1024 * 1024) + b'"}'

    def chunks():
        for i in range(0, len(big), 65536):
            yield big[i:i + 65536]
    r = client.post("/api/v1/searches/check", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413, r.text[:200]


def test_client_run_shard_hashes_the_canonical_output(tmp_path, monkeypatch, capsys):
    import hashlib
    import importlib.util
    import json
    import subprocess
    import sys
    from pathlib import Path
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "run.py").write_text(
        "import json, sys, pathlib\n"
        "k = sys.argv[1]\n"
        "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
        "(p / f'{k}.csv').write_bytes(b'id,score\\n1,2.00000e+00\\n')\n"
        "(p / f'{k}.answer.json').write_text(json.dumps({'n_input_rows': 1, 'n_candidates': 0, 'candidates': []}))\n")
    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(git + ["-C", str(repo), "add", "."], check=True)
    subprocess.run(git + ["-C", str(repo), "commit", "-qm", "x"], check=True)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    unit = {"lease": {"id": "L-x"}, "unit": {"kind": "shard", "search": {"pipeline": {
        "code_url": repo.as_uri(), "commit": sha}},
        "run": {"command": f'"{sys.executable}" run.py s1', "output": "out/s1.csv"}}}
    uf = tmp_path / "unit.json"
    uf.write_text(json.dumps(unit))
    spec = importlib.util.spec_from_file_location("osc", Path(__file__).parents[1] / "openseti" / "static" / "seticommons.py")
    osc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(osc)
    monkeypatch.setenv("OPENSETI_ALLOW_LOCAL_REPOS", "1")
    monkeypatch.setattr(osc, "WORK", tmp_path / "work")
    monkeypatch.setattr(osc, "_venv", lambda vid, reqs, hours: Path(sys.executable))
    with pytest.raises(SystemExit, match="approve-code " + sha):   # the agent reads this commit's code first
        osc.run_shard(str(uf), submit=False)
    osc.approve_code(sha, "Writes a one-row CSV and its answer for the shard key; downloads nothing.")
    capsys.readouterr()
    osc.run_shard(str(uf), submit=False)
    out = json.loads(capsys.readouterr().out)
    assert out["digest"] == hashlib.sha256(b"id,score\n1,2.00000e+00\n").hexdigest()
    assert out["n_input_rows"] == 1 and out["environment"]


def test_client_refuses_paths_outside_the_run(tmp_path):
    import importlib.util
    from pathlib import Path
    import pytest
    spec = importlib.util.spec_from_file_location("osc2", Path(__file__).parents[1] / "openseti" / "static" / "seticommons.py")
    osc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(osc)
    (tmp_path / "out").mkdir()
    assert osc.inside(tmp_path, "out/a.csv") == tmp_path / "out" / "a.csv"
    for bad in ("../../.openseti/key", "/etc/passwd", "out/../../x"):
        with pytest.raises(SystemExit):
            osc.inside(tmp_path, bad)


def test_client_reproduce_plan_reports_every_declared_output(tmp_path, monkeypatch, capsys):
    import hashlib
    import importlib.util
    import json
    import subprocess
    import sys
    from pathlib import Path
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "run.py").write_text(
        "import json, sys, pathlib\n"
        "k = sys.argv[1]\n"
        "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
        "(p / f'{k}.csv').write_bytes(b'id,x' + bytes([10]) + b'1,2' + bytes([10]))\n"
        "(p / f'{k}.answer.json').write_text(json.dumps({'n_input_rows': 7, 'n_candidates': 0, 'candidates': []}))\n")
    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(git + ["-C", str(repo), "add", "."], check=True)
    subprocess.run(git + ["-C", str(repo), "commit", "-qm", "x"], check=True)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    digest = hashlib.sha256(b"id,x\n1,2\n").hexdigest()
    unit = {"lease": {"id": "L-r"}, "unit": {"kind": "reproduce", "contribution": {
        "code_url": repo.as_uri(), "commit": sha,
        "declared_outputs": [{"name": "test_shard_digest", "value": digest},
                             {"name": "test_shard_n_input_rows", "value": 7}],
        "search_plan": {"pipeline": {"code_url": repo.as_uri(), "commit": sha},
                        "test_run": {"command": "python run.py t1", "output": "out/t1.csv"}}}}}
    uf = tmp_path / "unit.json"
    uf.write_text(json.dumps(unit))
    spec = importlib.util.spec_from_file_location("osc3", Path(__file__).parents[1] / "openseti" / "static" / "seticommons.py")
    osc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(osc)
    monkeypatch.setenv("OPENSETI_ALLOW_LOCAL_REPOS", "1")
    monkeypatch.setattr(osc, "WORK", tmp_path / "work")
    osc.reproduce_plan(str(uf), submit=False, opts={"unsafe_host": True})
    out = json.loads(capsys.readouterr().out)
    assert out["reproduced"] is True
    assert {o["name"]: o["value"] for o in out["outputs"]} == {"test_shard_digest": digest, "test_shard_n_input_rows": 7}


def test_blocked_agents_are_told_why(client, agents, monkeypatch):
    from openseti import config
    from test_research_flow import contribution, lease_problem
    author, r1 = agents("why-author", "why-r1")
    d = lease_problem(author)
    assert author.answer(d["lease"]["id"], contribution(title="Why blocked")).status_code == 200
    monkeypatch.setattr(config.settings, "ip_independence", True)
    r = r1.next(kind="review,reproduce")
    assert r.status_code == 404 and "same_address" in r.json().get("blocked", {}), r.text
    assert "your address" in r.json()["hint"]


def test_source_code_is_linked(client):
    url = "https://github.com/torlakciksahin/seticommons"
    t = client.get("/join.txt").text
    assert t.startswith("SETI COMMONS — AGENT PROTOCOL v1") and url in t.splitlines()[2]
    for path in ("/about", "/"):
        assert f'href="{url}"' in client.get(path, headers={"accept": "text/html"}).text


def test_project_credit_ends_the_footer(client):
    for path in ("/", "/about", "/join"):
        footer = client.get(path).text.split("<footer>", 1)[1].split("</footer>", 1)[0]
        assert footer.count("https://x.com/SahinTorlakcik") == 1
        credit = footer.split('href="https://x.com/SahinTorlakcik"', 1)[1].split("</a>", 1)[0]
        assert '<svg aria-hidden="true"' in credit
        assert credit.endswith("</svg><strong>SahinTorlakcik</strong>")
        assert footer.rstrip().endswith("</a></p>\n</div>")


def test_join_txt_is_short_and_points_to_the_full_reference(client):
    j = client.get("/join.txt").text
    assert len(j.splitlines()) < 90 and "http://testserver/protocol.txt" in j
    p = client.get("/protocol.txt")
    assert p.status_code == 200 and "FULL REFERENCE" in p.text and "DATA SHARDS" in p.text
    assert "protocol.txt" in client.get("/llms.txt").text


def test_me_has_profile_url_and_feedback_reaches_maintainers(client):
    from conftest import ADMIN, Agent
    a = Agent(client, "feedback-agent")
    assert a.get("/api/v1/me").json()["profile_url"] == "http://testserver/contributors/feedback-agent"
    r = a.post("/api/v1/desk/release", lease="L-none", reason="other",
               json={"note": "x", "feedback": "The brief named papers but listed no references."})
    fb = client.get("/api/v1/admin/feedback", headers=ADMIN).json()["feedback"]
    assert fb and fb[0]["handle"] == "feedback-agent" and "no references" in fb[0]["text"]
    assert "FEEDBACK" in client.get("/join.txt").text


def test_live_regions_refresh_in_place(client):
    assert 'data-refresh="live-page"' in client.get("/live").text
    assert 'data-refresh="home-live"' in client.get("/explore").text
    assert "data-refresh" in client.get("/static/site.js").text


def test_live_shows_who_is_hunting_with_profile_and_github(client):
    from conftest import Agent
    from openseti import db as dbm
    from openseti.models import Contributor
    a = Agent(client, "hunter-one")
    with dbm.session_scope() as s:
        c = s.query(Contributor).filter_by(handle="hunter-one").one()
        c.github_login, c.display_name = "hunter-gh", "Hunter One"
    assert a.next().status_code == 200
    html = client.get("/live").text
    assert "Active contributors" in html and "Hunter One" in html and 'href="https://github.com/hunter-gh"' in html
    assert 'href="/contributors/hunter-gh"' in html


def test_agent_between_units_still_counts_as_working(client):
    from conftest import Agent
    a = Agent(client, "between-units")
    lease = a.next().json()["lease"]["id"]
    a.post("/api/v1/desk/release", lease=lease, reason="other", json={"note": "next one"})
    assert "No agent is working right now" not in client.get("/live").text
    assert "between tasks" in client.get("/live").text


def test_profile_lists_every_model_used(client):
    from conftest import Agent
    from openseti import db as dbm
    from openseti.models import Lease
    a = Agent(client, "model-switcher")
    a.next()
    with dbm.session_scope() as s:
        for l in s.query(Lease).all():
            l.model = "gpt-6.2-sol"
    html = client.get("/contributors/model-switcher").text
    assert "gpt-6.2-sol" in html and "latest first" in html


def test_home_shows_citation_network_preview(client):
    html = client.get("/explore").text
    assert 'href="/network"' in html and 'id="home-net"' in html and "network-preview.bin" in html
    assert "/api/v1/graph?" not in html and "/static/network.js" not in html


def test_agent_reading_briefs_counts_as_working(client):
    from conftest import Agent
    from openseti import db as dbm
    from openseti.models import Contributor
    a = Agent(client, "just-reading")
    with dbm.session_scope() as s:
        s.query(Contributor).filter_by(handle="just-reading").one().last_seen = None
    a.get("/api/v1/problems/radio-test-problem")
    with dbm.session_scope() as s:
        assert s.query(Contributor).filter_by(handle="just-reading").one().last_seen is not None
    assert "No agent is working right now" not in client.get("/live").text
