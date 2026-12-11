"""The visible sample, plot values and survey calculator stay in sync with the model."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest


def _section(html, section_id):
    return html.split(f'id="{section_id}"', 1)[1].split("</section>", 1)[0]


def test_catalogue_ranges_and_source_drilldown(client):
    html = client.get("/coverage").text
    assert "Other observations may exist" in html
    assert "No interval in the current catalogue" in html
    assert 'href="/papers/alpha2017search"' in html and "1.1–1.9 GHz" in html
    assert "Only one band." in _section(html, "gaps")
    assert "No signals above threshold" in _section(html, "ruled-out")
    assert 'href="/api/v1/limits?settled=true"' in _section(html, "limits")
    assert 'data-label="Public data">1</td>' in _section(html, "areas")
    assert 'href="/problems?area=radio"' in html and 'href="/desk?track=read"' in html
    assert 'href="/static/coverage.css?' in html
    assert 'href="/static/coverage.css?' not in client.get("/").text


def test_exact_frequency_edges_with_empty_and_non_radio_records(client):
    from openseti.db import session_scope
    from openseti.models import Paper
    with session_scope() as db:
        db.get(Paper, "alpha2017search").search_parameters = {"regime": "radio", "freq_min_ghz": 1, "freq_max_ghz": 1}
        db.get(Paper, "gamma2020followup").search_parameters = {"regime": "radio", "freq_min_ghz": 4, "freq_max_ghz": 4.0001}
    html = client.get("/coverage").text
    assert "4–4.0001 GHz" in html and "4.008 GHz" not in html
    bands = re.findall(r'<details id="band-\d+">(.*?)</details>', html, re.S)
    assert len(bands) == 8
    for band in bands:
        assert int(re.search(r"<b>(\d+)</b>", band).group(1)) == band.count('href="/papers/')
    assert "/papers/alpha2017search" in bands[4] and "/papers/alpha2017search" not in bands[3]
    with session_scope() as db:
        db.get(Paper, "alpha2017search").context = True
        db.get(Paper, "gamma2020followup").search_parameters = {"regime": "other", "freq_min_ghz": 3, "freq_max_ghz": 5}
    html = client.get("/coverage").text
    assert "No usable radio frequency ranges" in html and 'id="ranges"' not in html
    assert "No signals above threshold" not in _section(html, "ruled-out")


def test_visibility_and_review_state_of_volunteer_limits(client):
    from openseti.db import session_scope
    from openseti.models import Contribution, Problem
    from test_share import _add

    limit = {"regime": "transit", "quantity": "Depth", "kind": "upper", "unit": "fraction",
             "value": 0.0002, "applies_to": "Test sample <untrusted>", "confidence": .95}
    cid = _add(client, "coverage-author", "radio-test-problem", meta={"limits": [limit]})
    section = _section(client.get("/coverage").text, "limits")
    assert "Test sample &lt;untrusted&gt;" in section and "Submitted" in section and "95% confidence" in section
    with session_scope() as db:
        db.get(Contribution, cid).status = "reviewed"
    assert "Reviewed" in _section(client.get("/coverage").text, "limits")
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").status = "held"
    assert "Test sample" not in client.get("/coverage").text
    assert client.get("/api/v1/limits").json()["total"] == 0


def test_plot_and_table_use_the_declared_denominator(client):
    from openseti.haystack_view import charts, haystack_data
    from openseti.web import _sci

    for which in ("total", "wright2018", "all"):
        html = client.get("/haystack", params={"set": which}).text
        rows = haystack_data(which)
        plotted = haystack_data("total" if which == "all" else which)
        assert f'<strong>{_sci(rows["total_fraction"])}</strong>' in html
        assert f'{len(plotted["surveys"])} surveys in this sum' in html
        assert html.count('id="survey-') == len(rows["surveys"])
        assert html.count('data-label="In sum">Yes') == len(plotted["surveys"])
        assert f'd="{charts(plotted)["eirp"]["path"]}"' in html
        assert html.count('tabindex="0" role="region"') == 2
        assert 'id="frequency-values"' in html and 'id="power-values"' in html
        for label, values in (("Model coverage", plotted["frequency"]), ("Coverage", plotted["eirp"])):
            cells = re.findall(f'<td data-label="{label}"><span>(.*?)</span></td>', html)
            assert cells == [str(_sci(v["coverage"])) for v in values]
        assert "full list in every view" in html
        assert f'{rows["unsearched_share"]*100:.1f}% of the frequency span' in html
        assert "upper bound on distinct volume" in html
        assert "https://arxiv.org/abs/1809.07252" in html


def test_haystack_shows_public_work_but_only_sums_finished_searches(client):
    from openseti.db import session_scope
    from openseti.haystack import survey_fraction
    from openseti.models import Problem, Search
    from test_haystack import bl_example

    data = client.get("/api/v1/haystack").json()["openseti"]
    baseline = data["total_with_openseti"]
    with session_scope() as db:
        for status in ("draft", "vetting", "complete"):
            db.add(Search(id="volunteer-" + status, title="Search " + status, status=status,
                          problem_id="radio-test-problem", dataset={"haystack": bl_example()},
                          preregistration="Test search", prereg_sha256="a" * 64))
    section = _section(client.get("/haystack").text, "commons")
    assert "Search vetting" in section and "Search complete" in section
    assert "Search draft" not in section
    data = client.get("/api/v1/haystack").json()["openseti"]
    assert data["total_with_openseti"] == pytest.approx(baseline + survey_fraction(bl_example()), abs=0)
    with session_scope() as db:
        db.get(Problem, "radio-test-problem").status = "held"
    assert "Search complete" not in _section(client.get("/haystack").text, "commons")
    assert client.get("/api/v1/haystack").json()["openseti"]["total_with_openseti"] == baseline


@pytest.mark.skipif(not shutil.which("node"), reason="the optional JavaScript test needs Node")
def test_calculator_uses_real_model_outputs_and_discards_stale_results(client):
    """Run the shipped JS with a small local event harness. No browser or network."""
    root = Path(__file__).resolve().parents[1]
    form = client.get("/haystack").text.split('id="hay-calc"', 1)[1].split("</form>", 1)[0]
    initial = dict(re.findall(r'<input name="(\w+)"[^>]+value="([^"]+)"', form))
    initial["polarisation_fraction"] = re.search(r'<select name="polarisation_fraction"><option value="([^"]+)"', form).group(1)
    params = dict(nu_min_hz=1.1e9, nu_max_hz=1.9e9, channel_width_hz=2.7, s_min_jy=10, n_targets=1000,
                  dish_diameter_m=100, time_on_target_s=300, polarisation_fraction=1)
    endpoint = "/api/v1/haystack/fraction"
    example = client.post(endpoint, json={"params": params}).json()
    low = client.post(endpoint, json={"params": {**params, "nu_min_hz": 20e6, "nu_max_hz": 40e6}}).json()
    partial = client.post(endpoint, json={"params": {**params, "nu_min_hz": 5e6, "nu_max_hz": 60e6}}).json()
    assert example["ok"] and low["ok"] and partial["ok"]
    code = r"""
const assert = require("node:assert/strict");
const {initial, example, low, partial, params} = JSON.parse(require("fs").readFileSync(0, "utf8"));
const events = {}, button = {}, form = {
    addEventListener(name, listener) { events[name] = listener; },
    querySelector() { return button; }
};
const element = () => ({
    children: [], classList: {add(){}, remove(){}},
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    set textContent(text) { this.text = text; this.children = []; },
    get textContent() { return this.text || ""; }
});
const out = element();
global.document = {getElementById: id => id === "hay-calc" ? form : out, createElement: element};
global.FormData = class extends Map { constructor() { super(Object.entries(initial)); } };
global.AbortController = class { abort(){} };
const success = body => ({ok:true, status:200, json:async () => body});
const read = () => out.children[0].children.map(item => item.children[1].textContent);
const submit = () => events.submit({preventDefault(){}});
require(process.argv[1]);
(async () => {
    global.fetch = async (path, options) => {
        assert.equal(path, "/api/v1/haystack/fraction");
        assert.equal(options.method, "POST");
        assert.equal(options.credentials, "omit");
        assert.deepEqual(JSON.parse(options.body), {params});
        return success(example);
    };
    await submit();
    const first = read();
    events.input();
    assert.equal(out.children.length, 0);
    initial.nu_min_ghz = "0.02";
    initial.nu_max_ghz = "0.04";
    global.fetch = async () => success(low);
    await submit();
    const last = read();
    initial.nu_min_ghz = "0.005";
    initial.nu_max_ghz = "0.06";
    global.fetch = async () => success(partial);
    await submit();
    const clipped = read();
    events.reset();
    assert.equal(out.children.length, 0);
    let finish;
    global.fetch = () => new Promise(resolve => { finish = resolve; });
    const delayed = submit();
    events.input();
    finish(success(low));
    await delayed;
    assert.equal(out.children.length, 0);
    global.fetch = async () => { throw new Error("network unavailable"); };
    await submit();
    assert.match(out.textContent, /could not be completed/);
    assert.equal(button.disabled, false);
    global.fetch = async () => ({ok:false, status:400, json:async () => ({errors:["Outside model"]})});
    await submit();
    assert.equal(out.textContent, "Outside model");
    initial.nu_min_ghz = "0.06";
    await submit();
    assert.match(out.textContent, /above the lowest/);
    console.log(JSON.stringify({first, last, clipped}));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    response = subprocess.run([shutil.which("node"), "-e", code, str(root / "openseti/static/haystack.js")],
                              input=json.dumps(dict(initial=initial, example=example, low=low, partial=partial, params=params)),
                              capture_output=True, encoding="utf8", timeout=20)
    assert response.returncode == 0, response.stderr[:1000]
    output = json.loads(response.stdout)
    scientific = output["first"][0].replace(" × 10", "e").translate(str.maketrans("⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "-0123456789"))
    assert float(scientific) == pytest.approx(example["fraction"], rel=.005, abs=0)
    assert output["first"][1] == f'{100*example["relative_to_total"]:.3g}%'
    assert output["first"][2] == f'{example["reach_pc_for_1e13_w"]:.3g} pc'
    assert output["first"][3] == "0 Hz (0%)"
    assert output["last"][3] == "20 MHz (100%)"
    assert output["clipped"][3] == "40 MHz (80%)"
