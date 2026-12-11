"""Check the public explanation against the real channel and reading-list fixtures, without a database."""
from pathlib import Path
from types import SimpleNamespace

import yaml

from openseti.web import templates

SEED = Path(__file__).resolve().parents[1] / "seed"


def test_optical_searches_and_exploratory_light_curves_are_distinguished():
    channels = yaml.safe_load((SEED / "channels.yaml").read_text(encoding="utf-8"))["channels"]
    studies = yaml.safe_load((SEED / "studies.yaml").read_text(encoding="utf-8"))["studies"]
    channel = next(c for c in channels if c["id"] == "flashes")
    study = next(c for c in studies if c["channel"] == "flashes")
    assert "cabrales2024searching" in {r["id"] for r in study["reading"]}
    case = {**study, "reading": [], "steps": [{**s, "status": "open"} for s in study["steps"]]}
    page = templates.get_template("channel.html").render(
        c=channel, request=SimpleNamespace(url=SimpleNamespace(path="/channels/flashes")),
        study=case, available=set(), base_url="https://example.org",
        s={"progress": 0, "questions": 3, "tasks_moved": 0}, questions=[], moves=[], others=[])
    assert "<h1>Optical pulses and transients</h1>" in page
    assert "https://arxiv.org/abs/2306.17680" in page and "nanoseconds" in page
    assert "Optical SETI" in page and "pulsed lasers" in page
    assert "https://arxiv.org/abs/2402.11037" in page and "SN 1987A" in page
    assert "SETI Ellipsoid" in page and "two-minute cadence" in page
    assert "/problems/study-sn1987a-evidence" in page
    listing = templates.get_template("_research.html").module.index
    for mode, link in (("questions", "/channels/flashes"), ("reading", "/papers?case=flashes#list")):
        html = listing([study], mode)
        assert link in html and "Optical pulses and transients" in html and "TESS" in html
